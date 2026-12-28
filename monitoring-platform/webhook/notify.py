import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPException
from urllib.request import Request, urlopen

from duty import schedule


def events(payload):
    if isinstance(payload.get('text'), str) and payload['text'].strip():
        yield {'status': 'report', 'text': payload['text'], 'labels': {}}
        return
    if not payload.get('alerts'):
        raise ValueError('empty alerts')
    for alert in payload['alerts']:
        labels = alert['labels']
        info = alert.get('annotations', {})
        status = alert.get('status', payload.get('status'))
        if (status not in ('firing', 'resolved') or not isinstance(labels, dict) or not labels.get('alertname')
                or not all(isinstance(value, str) for value in labels.values())):
            raise ValueError('invalid alert')
        identity = json.dumps([labels, alert.get('startsAt')], sort_keys=True)
        incident = hashlib.sha256(identity.encode()).hexdigest()[:20]
        text = '\n'.join([
            f"[{status}] {labels['alertname']} {labels.get('severity', '')} #{incident}",
            f"环境 {labels.get('env', '-')} · 负责人 {labels.get('team', 'operations')}",
            f"主机 {labels.get('hostname', labels.get('instance', '-'))} · 服务 {labels.get('service') or labels.get('container') or labels.get('job', '-')}",
            info.get('summary', ''), info.get('description', ''),
            alert.get('endsAt' if status == 'resolved' else 'startsAt', ''),
            info.get('dashboard_url') or os.getenv('DASHBOARD_URL', ''),
            info.get('runbook_url') or os.getenv('RUNBOOK_URL', '')])
        yield {'id': incident, 'status': status, 'labels': labels, 'text': text}


def send(channel, event):
    kind = channel.get('type', 'json')
    payload = event
    if kind in ('wecom', 'dingtalk'):
        payload = {'msgtype': 'text', 'text': {'content': event['text']}}
    elif kind == 'feishu':
        payload = {'msg_type': 'text', 'content': {'text': event['text']}}
    request = Request(channel['url'], json.dumps(payload, ensure_ascii=False).encode(), {'Content-Type': 'application/json'})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=3) as response:
                body = response.read(65536)
                data = json.loads(body) if body else {}
                if not isinstance(data, dict):
                    raise ValueError('invalid response')
                if kind == 'json':
                    if not body or data.get('ok') is True or data.get('status') == 'ok':
                        return True
                elif data.get('code' if kind == 'feishu' else 'errcode') == 0:
                    return True
        except (OSError, HTTPException, ValueError):
            pass
        if attempt < 2:
            time.sleep(0.25 * (attempt + 1))
    return False


class Gateway:
    def __init__(self, routes, path, roster='[]'):
        self.routes = routes
        self.shifts = schedule(roster, routes)
        self.failed = 0
        self.last_run = 0
        self.last_cleanup = 0
        self.lock = threading.Lock()
        self.lanes = [threading.Lock() for _ in range(128)]
        if routes is None and path is None:
            return
        for key in (() if routes is None else ('default', 'escalation')):
            if key not in routes:
                raise ValueError('missing notification route: ' + key)
        for channel in (routes or {}).values():
            if not channel['url'].startswith(('http://', 'https://')) or channel.get('type', 'json') not in ('json', 'wecom', 'feishu', 'dingtalk'):
                raise ValueError('invalid channel')
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, event TEXT, due REAL, escalated INTEGER, sent REAL)')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS outbox (
                id TEXT, channel TEXT, reason TEXT, retry REAL, attempts INTEGER DEFAULT 0,
                PRIMARY KEY(id, channel));
            CREATE TABLE IF NOT EXISTS timeline (
                id TEXT, at REAL, actor TEXT, action TEXT, detail TEXT);
            CREATE INDEX IF NOT EXISTS timeline_by_id ON timeline(id, at);
            CREATE INDEX IF NOT EXISTS outbox_by_retry ON outbox(retry);
            CREATE INDEX IF NOT EXISTS timeline_by_time ON timeline(at);
        ''')

    @property
    def pending(self):
        if self.routes is None:
            return 0
        with self.lock:
            return self.db.execute('SELECT count(*) FROM outbox').fetchone()[0]

    def record(self, key, action, detail=''):
        self.db.execute('INSERT INTO timeline VALUES (?,?,?,?,?)', (key, time.time(), 'gateway', action, detail))

    def deliver(self, channel, event):
        if channel in self.routes and send(self.routes[channel], event):
            return True
        self.failed += 1
        return False

    def notify(self, event):
        return self.batch([event])

    def batch(self, items):
        if items[0]['status'] == 'report':
            return self.routes is not None and self.deliver('default', items[0])
        keys = {}
        for event in items:
            key = event['id']
            with self.lanes[hash(key) % len(self.lanes)]:
                self.prepare(event)
                keys[key] = None
        if self.routes is None:
            return True
        results = [self.retry(key) for key in keys]
        return all(results)

    def prepare(self, event):
        if self.routes is None:
            print(json.dumps(dict(event, delivery='demo'), ensure_ascii=False), flush=True)
            if not hasattr(self, 'db'):
                return
        labels = event['labels']
        team = labels.get('team', 'operations')
        route = labels.get('env', 'monitoring') + '/' + team
        if route not in (self.routes or {}):
            route = 'default'
        now = time.time()
        for shift in self.shifts:
            if shift['team'] == team and shift['start'] <= now < shift['end']:
                route = shift['route']
                break
        self.stage(event, route)

    def stage(self, event, route):
        with self.lock, self.db:
            self.db.execute('BEGIN IMMEDIATE')
            now = time.time()
            key = event['id']
            labels = event['labels']
            row = self.db.execute('SELECT event,due,escalated,sent FROM incidents WHERE id=?', (key,)).fetchone()
            resolved = event['status'] == 'resolved'
            demo = self.routes is None
            if row and not demo and json.loads(row[0]).get('demo'):
                self.db.execute("UPDATE timeline SET action='demo_acknowledged' WHERE id=? AND action='acknowledged'", (key,))
                row = None
            elif row and demo and not json.loads(row[0]).get('demo'):
                return
            if row:
                previous = json.loads(row[0])['status']
                if previous == 'resolved':
                    return
                if not resolved and (not row[3] or now - row[3] < 300):
                    return
            due = row[1] if row else (now + 600 if labels.get('severity') == 'critical' else None)
            escalated = row[2] if row else 0
            if resolved:
                self.db.execute('DELETE FROM outbox WHERE id=?', (key,))
                due = None
                for (previous_route,) in self.db.execute("SELECT DISTINCT detail FROM timeline WHERE id=? AND action='delivered'", (key,)):
                    if previous_route not in (route, 'escalation') and previous_route in (self.routes or {}):
                        self.enqueue(key, previous_route, 'recovery')
            self.db.execute('INSERT OR REPLACE INTO incidents VALUES (?,?,?,?,?)',
                            (key, json.dumps(dict(event,demo=True) if demo else event), None if demo else due, escalated, now if demo else 0))
            self.record(key, event['status'] if not row or resolved else 'repeat', 'demo' if demo else '')
            if demo:
                return
            self.enqueue(key, route, 'primary')
            if resolved and escalated:
                self.enqueue(key, 'escalation', 'recovery')

    def enqueue(self, key, channel, reason):
        self.db.execute('INSERT OR IGNORE INTO outbox(id,channel,reason,retry) VALUES (?,?,?,0)', (key, channel, reason))

    def flush(self, key):
        with self.lock:
            data = self.db.execute('SELECT event FROM incidents WHERE id=?', (key,)).fetchone()[0]
        event = json.loads(data)
        critical = event['status'] == 'firing' and event['labels'].get('severity') == 'critical'
        for backup in (False, True):
            with self.lock:
                jobs = self.db.execute("SELECT channel,reason,attempts FROM outbox WHERE id=? AND (channel='escalation')=? AND retry<=?",
                                       (key, backup, time.time())).fetchall()
            for channel, reason, attempts in jobs:
                prefix = {'timeout': '【超时未确认】', 'failover': '【主渠道不可用】'}.get(reason, '')
                ok = self.deliver(channel, dict(event, text=prefix + event['text']))
                with self.lock, self.db:
                    if ok or attempts < 3 or attempts % 12 == 0:
                        self.record(key, 'delivered' if ok else 'failed', channel)
                    if ok:
                        self.db.execute('DELETE FROM outbox WHERE id=? AND channel=?', (key, channel))
                        self.db.execute('UPDATE incidents SET sent=? WHERE id=?', (time.time(), key))
                        if backup and critical:
                            self.db.execute('UPDATE incidents SET escalated=1,due=NULL WHERE id=?', (key,))
                            self.db.execute('DELETE FROM outbox WHERE id=?', (key,))
                        elif critical:
                            self.db.execute("DELETE FROM outbox WHERE id=? AND reason='failover'", (key,))
                    else:
                        retry = time.time() + min(300, 30 * 2 ** min(attempts, 4))
                        self.db.execute('UPDATE outbox SET attempts=attempts+1,retry=? WHERE id=? AND channel=?', (retry, key, channel))
                        if not backup and critical:
                            self.enqueue(key, 'escalation', 'failover')
        with self.lock:
            return not self.db.execute('SELECT 1 FROM outbox WHERE id=?', (key,)).fetchone()

    def retry(self, key):
        with self.lanes[hash(key) % len(self.lanes)]:
            return self.flush(key)

    def escalate(self):
        with self.lock, self.db:
            self.last_run = time.time()
            if self.last_run - self.last_cleanup >= 86400:
                expired = self.db.execute('''SELECT id FROM timeline GROUP BY id HAVING max(at) < ?
                    AND count(CASE WHEN action='resolved' THEN 1 END)>0
                    AND id NOT IN (SELECT id FROM outbox)''', (self.last_run - 90 * 86400,)).fetchall()
                self.db.executemany('DELETE FROM incidents WHERE id=?', expired)
                self.db.executemany('DELETE FROM timeline WHERE id=?', expired)
                self.last_cleanup = self.last_run
            if self.routes is None:
                return
            self.db.execute("INSERT OR IGNORE INTO outbox(id,channel,reason,retry) SELECT id,'escalation','timeout',0 FROM incidents WHERE due<=?", (self.last_run,))
            jobs = self.db.execute('SELECT DISTINCT id FROM outbox WHERE retry<=? ORDER BY retry LIMIT 50', (self.last_run,)).fetchall()
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(self.retry, (key for key, in jobs)))


def acknowledge(path, key, actor='operator', detail=''):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT event FROM incidents WHERE id=?', (key,)).fetchone()
        if not row or json.loads(row[0])['status'] != 'firing':
            return 0
        changed = db.execute("""UPDATE incidents SET due=NULL WHERE id=? AND NOT EXISTS
            (SELECT 1 FROM timeline WHERE id=? AND action='acknowledged')""", (key, key)).rowcount
        if changed:
            db.execute("DELETE FROM outbox WHERE id=? AND reason='timeout'", (key,))
            db.execute('INSERT INTO timeline VALUES (?,?,?,?,?)', (key, time.time(), actor, 'acknowledged', detail))
        return changed


if __name__ == '__main__':
    sys.exit(0 if acknowledge('notifications.db', sys.argv[1]) else '未找到待确认事件')
