"""Local operations desk. Grafana authenticates every API request; no session store."""
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from duty import schedule
from notify import acknowledge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'deploy'))
import inventory
from trading.daily import daily
from trading.engine import rehearse
from trading.simulator import DAY_SCENARIOS, SCENARIOS, sample_day

UI = Path(__file__).with_name('ui')
DATABASE = Path('notifications.db')
REPORT = re.compile(r'(?:daily|weekly|monthly)-\d{4}-\d{2}-\d{2}\.json')
INCIDENT = re.compile('/api/incidents/([a-f0-9]{20})')
PAGES = {'/': ('index.html', 'text/html'), '/ops.css': ('ops.css', 'text/css'), '/ops.js': ('ops.js', 'text/javascript'),
         '/mark.svg': ('mark.svg', 'image/svg+xml')}
ORG = int(os.getenv('OPS_ORG_ID', '1'))
SHIFTS = schedule(os.getenv('DUTY_ROSTER'))


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def upstream(host, path, auth=None, body=None):
    headers = {'Content-Type': 'application/json'}
    if auth:
        headers['Authorization'] = auth
    with closing(HTTPConnection(host, timeout=4)) as client:
        client.request('GET' if body is None else 'POST', path,
                       body=None if body is None else json.dumps(body).encode(), headers=headers)
        response = client.getresponse()
        if auth and response.status in (401, 403):
            raise Problem(401, 'Grafana 未通过身份验证')
        if response.status != 200:
            raise Problem(502, '上游服务未确认操作')
        return json.loads(response.read(4 * 1024 * 1024))


def identity(auth):
    if not auth or len(auth) > 4096 or not re.fullmatch('Basic [A-Za-z0-9+/]+=*', auth):
        raise Problem(401, '请先登录')
    user = upstream('grafana:3000', '/api/user', auth)
    memberships = upstream('grafana:3000', '/api/user/orgs', auth)
    for membership in memberships:
        if membership['orgId'] == ORG and membership['role'] in ('Admin', 'Editor', 'Viewer') and user.get('login'):
            return {'name': user['login'], 'role': membership['role']}
    raise Problem(403, '当前账号不属于授权组织')


def overview(db, params):
    state = params.get('state', ['all'])[0]
    search = params.get('q', [''])[0].strip()[:80]
    page = max(0, min(100000, int(params.get('page', ['0'])[0])))
    view = '''WITH queue AS (
        SELECT incidents.*, (SELECT max(at) FROM timeline WHERE id=incidents.id) AS updated,
        (SELECT actor FROM timeline WHERE id=incidents.id AND action='acknowledged' LIMIT 1) AS owner,
        (SELECT count(*) FROM outbox WHERE id=incidents.id) AS pending
        FROM incidents), entries AS (
        SELECT *, CASE WHEN json_extract(event,'$.status')='resolved' THEN 'resolved'
                       WHEN owner IS NOT NULL THEN 'assigned' ELSE 'open' END AS state FROM queue) '''
    counts = dict(db.execute(view + 'SELECT state,count(*) FROM entries GROUP BY state'))
    counts['pending'] = db.execute('SELECT count(*) FROM outbox').fetchone()[0]
    rows = db.execute(view + '''SELECT * FROM entries WHERE (?='all' OR state=? OR (?='pending' AND pending>0))
        AND instr(lower(id || ' ' || json_extract(event,'$.text') || ' ' || coalesce(owner,'')),lower(?))>0
        ORDER BY state='resolved',state='assigned',updated DESC,id LIMIT 51 OFFSET ?''',
                      (state, state, state, search, page * 50)).fetchall()
    incidents = []
    for row in rows[:50]:
        event = json.loads(row['event'])
        incidents.append(dict(id=row['id'], labels=event['labels'], updated=row['updated'], state=row['state'],
                              owner=row['owner'], escalated=row['escalated'], pending=row['pending']))
    metrics = {}
    for filename in ('backup.prom', 'inspection.prom'):
        path = ROOT / 'prometheus/textfile' / filename
        if path.is_file():
            for line in path.read_text(encoding='utf8').splitlines():
                if re.fullmatch(r'(monitoring_backup|inspection)_\w+ -?\d+(?:\.\d+)?', line):
                    key, value = line.split()
                    metrics[key] = float(value)
    return dict(incidents=incidents, more=len(rows) > 50, counts=counts, metrics=metrics,
                demo=os.getenv('NOTIFY_MODE') != 'production', shifts=[shift for shift in SHIFTS if shift['end'] > time.time()][:40])


def detail(db, key):
    row = db.execute('SELECT * FROM incidents WHERE id=?', (key,)).fetchone()
    if not row:
        raise Problem(404, '没有找到事件')
    history = db.execute('SELECT * FROM timeline WHERE id=? ORDER BY at DESC,rowid DESC LIMIT 200', (key,))
    owner = db.execute("SELECT actor FROM timeline WHERE id=? AND action='acknowledged'", (key,)).fetchone()
    jobs = db.execute('SELECT channel,retry,attempts FROM outbox WHERE id=?', (key,))
    return dict(event=json.loads(row['event']), due=row['due'], owner=owner[0] if owner else None,
                timeline=[dict(item) for item in history], pending=[dict(item) for item in jobs])


def silence(info, actor, reason, minutes):
    labels = info['event']['labels']
    if not info['owner'] or info['event']['status'] != 'firing' or info['pending']:
        raise Problem(409, '仅可对已确认且投递完成的活动事件设置维护窗口')
    if minutes not in (15, 30, 60, 120) or labels.get('alertname') in ('Watchdog', 'HeartbeatMissing', 'NotificationQueueStalled'):
        raise Problem(400, '维护时长或事件类型不允许')
    if not any(labels.get(name) for name in ('hostname', 'instance', 'address', 'service')):
        raise Problem(400, '缺少明确的维护对象')
    now = time.time()
    payload = {'createdBy': actor, 'comment': reason,
               'startsAt': datetime.fromtimestamp(now, timezone.utc).isoformat(),
               'endsAt': datetime.fromtimestamp(now + minutes * 60, timezone.utc).isoformat(),
               'matchers': [dict(name=key, value=value, isRegex=False, isEqual=True) for key, value in labels.items()]}
    return upstream('alertmanager:9093', '/api/v2/silences', body=payload)['silenceID']


def audit(db, key, actor, action, message):
    db.execute('INSERT INTO timeline VALUES (?,?,?,?,?)', (key, time.time(), actor, action, message))


def update(db, key, user, body):
    actor, role = user['name'], user['role']
    action = body.get('action')
    message = body.get('message', '')
    if role == 'Viewer' or (role != 'Admin' and action in ('silence', 'retry')):
        raise Problem(403, '该操作需要更高权限')
    if not isinstance(message, str) or len(message) > 1000 or (action != 'ack' and not message.strip()):
        raise Problem(400, '请填写处理说明，最多 1000 字')
    info = detail(db, key)
    if action == 'ack':
        if not acknowledge(DATABASE, key, actor, message.strip()):
            raise Problem(409, '事件已接手或已经恢复，请刷新')
    elif action == 'note':
        audit(db, key, actor, 'note', message.strip())
    elif action == 'retry':
        if not db.execute('UPDATE outbox SET retry=0 WHERE id=? AND retry>?', (key, time.time())).rowcount:
            raise Problem(409, '没有可提前重试的任务')
        audit(db, key, actor, 'retry', message.strip())
    elif action == 'silence':
        minutes = body.get('minutes')
        token = silence(info, actor, message.strip(), minutes)
        audit(db, key, actor, 'silence', f'{minutes} 分钟 · {message.strip()} · {token}')
    else:
        raise Problem(400, '操作不在允许范围内')
    return detail(db, key)


def assets():
    data = inventory.snapshot()
    result = dict(data, base=inventory.revision(data), status={})
    try:
        query = 'up{job=~"node-exporter|cadvisor|middleware"} or probe_success{job="business-http"}'
        samples = upstream('prometheus:9090', '/api/v1/query?' + urlencode({'query': query}))
        if samples['status'] == 'success' and not samples.get('warnings'):
            result['status'] = {row['metric']['instance']: row['value'][1] for row in samples['data']['result']}
    except (Problem, HTTPException, OSError, KeyError, ValueError, TypeError):
        pass
    result['middleware'] = inventory.middleware()
    result['edges'] = inventory.topology(data['hosts'], data['business'] + result['middleware'])
    return result


def api(db, user, path, params, body):
    match = INCIDENT.fullmatch(path)
    if body is not None:
        if not isinstance(body, dict):
            raise Problem(400, '请求格式错误')
        if match:
            return update(db, match[1], user, body)
        if path == '/api/changes' and user['role'] == 'Admin':
            try:
                change = inventory.validate_change(body, inventory.snapshot())
            except ValueError as error:
                raise Problem(400, str(error)) from error
            audit(db, 'assets', user['name'], 'draft', body['reason'] + ' · ' + inventory.revision(change)[:12])
            return dict(change, reason=body['reason'], base=body['base'], author=user['name'])
        raise Problem(403, '无此操作权限')
    if path == '/api/overview':
        return dict(overview(db, params), user=user)
    if match:
        return detail(db, match[1])
    if path == '/api/assets':
        return assets()
    if path == '/api/trading':
        scenario = params.get('scenario', ['healthy'])[0]
        if scenario not in SCENARIOS:
            raise Problem(400, '无此模拟场景')
        return dict(rehearse(scenario), scenarios=SCENARIOS)
    if path == '/api/trading/day':
        snapshots = sample_day()
        report = daily(snapshots[0]['scope']['day'], snapshots)
        for period, name in zip(report['periods'], DAY_SCENARIOS):
            period['scenario'] = name
        return report
    if path == '/api/audit' and user['role'] == 'Admin':
        return [dict(row) for row in db.execute("SELECT * FROM timeline WHERE action IN ('acknowledged','demo_acknowledged','note','silence','retry','draft') ORDER BY at DESC LIMIT 300")]
    reports = ROOT / 'reports'
    if path == '/api/reports':
        return sorted([item.name for item in reports.glob('*.json') if REPORT.fullmatch(item.name)
                       and item.is_file() and not item.is_symlink()], key=lambda name: name[-15:], reverse=True)
    if path.startswith('/api/reports/') and REPORT.fullmatch(path[13:]):
        report = reports / path[13:]
        if report.is_file() and not report.is_symlink() and report.stat().st_size <= 8 * 1024**2:
            return json.loads(report.read_text(encoding='utf8'))
    raise Problem(404, '没有找到该资源')


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, data, mime='application/json'):
        content = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)

    def handle_request(self):
        try:
            address = urlsplit(self.path)
            path = address.path
            if self.command == 'GET' and path in PAGES:
                name, mime = PAGES[path]
                return self.reply(200, (UI / name).read_bytes(), mime)
            if self.command == 'GET' and path == '/health':
                with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True)) as db:
                    db.execute('SELECT 1 FROM incidents LIMIT 1')
                return self.reply(200, {'status': 'ok'})
            if self.headers.get('X-Ops-Request') != 'desk' or self.headers.get('Sec-Fetch-Site') == 'cross-site':
                raise Problem(403, '仅支持同源请求')
            user = identity(self.headers.get('Authorization'))
            body = None
            if self.command == 'POST':
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 1024**2 or self.headers.get_content_type() != 'application/json':
                    raise Problem(400, '操作需要 JSON 数据')
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise Problem(400, '请求格式错误')
            with closing(sqlite3.connect(DATABASE, timeout=5)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA temp_store=MEMORY')
                result = api(db, user, path, parse_qs(address.query), body)
            self.reply(200, result)
        except Problem as error:
            self.reply(error.status, {'error': str(error)})
        except (ValueError, TypeError, IndexError, KeyError):
            self.reply(400, {'error': '请求或数据格式不正确'})
        except (HTTPException, OSError, sqlite3.Error):
            self.reply(503, {'error': '服务暂不可用，请检查 Grafana、通知网关和存储'})

    do_GET = handle_request
    do_POST = handle_request

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    DATABASE = DATABASE.resolve()
    ThreadingHTTPServer(('0.0.0.0', 8090), Handler).serve_forever()
