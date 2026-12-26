import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
from contextlib import closing
from http.client import HTTPException
from urllib.request import Request, urlopen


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
        if status not in ('firing', 'resolved') or not labels['alertname']:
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
    def __init__(self, routes, path):
        self.routes = routes
        self.failed = 0
        self.lock = threading.Lock()
        if routes is None:
            return
        for key in ('default', 'escalation'):
            if key not in routes:
                raise ValueError('missing notification route: ' + key)
        for channel in routes.values():
            if not channel['url'].startswith(('http://', 'https://')) or channel.get('type', 'json') not in ('json', 'wecom', 'feishu', 'dingtalk'):
                raise ValueError('invalid channel')
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, event TEXT, due REAL, escalated INTEGER, sent REAL)')

    def deliver(self, channel, event):
        if send(self.routes[channel], event):
            return True
        self.failed += 1
        return False

    def notify(self, event):
        if self.routes is None:
            print(json.dumps(dict(event, delivery='demo'), ensure_ascii=False), flush=True)
            return event['status'] != 'report'
        labels = event['labels']
        team = labels.get('team', 'operations')
        route = 'default' if event['status'] == 'report' else labels.get('env', 'monitoring') + '/' + team
        if route not in self.routes:
            route = 'default'
        if event['status'] == 'report':
            return self.deliver(route, event)
        with self.lock, self.db:
            now = time.time()
            key = event['id']
            self.db.execute('DELETE FROM incidents WHERE sent < ? AND due IS NULL AND escalated=0', (now - 86400,))
            row = self.db.execute('SELECT event,due,escalated,sent FROM incidents WHERE id=?', (key,)).fetchone()
            resolved = event['status'] == 'resolved'
            if row and json.loads(row[0])['status'] == event['status'] and now - row[3] < 300:
                return True
            if not self.deliver(route, event):
                return False
            due = row[1] if row else now + 600 if labels.get('severity') == 'critical' else None
            escalated = row[2] if row else 0
            if resolved:
                if escalated and not self.deliver('escalation', event):
                    return False
                due, escalated = None, 0
            self.db.execute('INSERT OR REPLACE INTO incidents VALUES (?,?,?,?,?)', (key, json.dumps(event), due, escalated, now))
            return True

    def escalate(self):
        with self.lock, self.db:
            rows = self.db.execute('SELECT id,event FROM incidents WHERE due <= ?', (time.time(),)).fetchall()
            for key, data in rows:
                event = json.loads(data)
                event['text'] = '【超时未确认】' + event['text']
                if self.deliver('escalation', event):
                    self.db.execute('UPDATE incidents SET due=NULL, escalated=1 WHERE id=?', (key,))


def acknowledge(path, key):
    with closing(sqlite3.connect(path)) as db, db:
        return db.execute('UPDATE incidents SET due=NULL WHERE id=? AND due IS NOT NULL', (key,)).rowcount


if __name__ == '__main__':
    sys.exit(0 if acknowledge('notifications.db', sys.argv[1]) else '未找到待确认事件')
