import json
import os
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from canary import Canary
from notify import Gateway, events


gateway = Gateway(None, None)
canary = Canary()
last_heartbeat = 0


class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        global last_heartbeat
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2**20:
                return self.reply(400)
            payload = json.loads(self.rfile.read(length))
            if self.path == '/heartbeat':
                if payload.get('receiver') != 'heartbeat' or not any(
                    alert['labels']['alertname'] == 'Watchdog' and alert['status'] == 'firing'
                    for alert in payload['alerts']
                ):
                    return self.reply(400)
                last_heartbeat = time.time()
                return self.reply(200)
            if self.path not in ('/', '/alert', '/report'):
                return self.reply(404)
            batch = list(events(payload))
        except (ValueError, AttributeError, TypeError, KeyError):
            return self.reply(400)
        try:
            delivered = gateway.batch(batch)
        except sqlite3.Error:
            return self.reply(503)
        self.reply(200 if delivered else 503)

    def do_GET(self):
        if self.path == '/metrics':
            lines = [f'webhook_last_heartbeat_timestamp_seconds {last_heartbeat}',
                     f'notification_pending_deliveries {gateway.pending}',
                     f'notification_scheduler_last_run_seconds {gateway.last_run}',
                     f'notification_failures_total {gateway.failed}',
                     f'notification_demo_mode {int(gateway.routes is None)}', *canary.metrics()]
            return self.reply(200, ('\n'.join(lines) + '\n').encode())
        if self.path == '/heartbeat':
            return self.reply(200 if time.time() - last_heartbeat < 180 else 503)
        self.reply(200 if self.path == '/' else 404)

    def reply(self, code, body=None):
        self.send_response(code)
        self.send_header('Content-Type', 'text/plain; version=0.0.4' if body else 'application/json')
        body = body or json.dumps({'status': 'ok' if code == 200 else 'error'}, separators=(',', ':')).encode()
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def scheduler():
    while True:
        try:
            gateway.escalate()
        except sqlite3.Error:
            print('通知队列暂时不可用，稍后重试', flush=True)
        time.sleep(30)


if __name__ == '__main__':
    mode = os.getenv('NOTIFY_MODE', 'demo')
    if os.getenv('DEPLOY_ENV') == 'production' and mode != 'production':
        raise ValueError('生产环境不允许使用演示通知')
    if mode == 'production':
        routes = json.loads(os.environ['NOTIFY_ROUTES'])
        if not isinstance(routes, dict) or not os.getenv('RUNBOOK_URL') or not os.getenv('DASHBOARD_URL'):
            raise ValueError('请配置通知路由、看板和处理手册')
        gateway = Gateway(routes, 'notifications.db', os.getenv('DUTY_ROSTER'))
    elif mode != 'demo':
        raise ValueError('invalid NOTIFY_MODE')
    else:
        gateway = Gateway(None, 'notifications.db')
    threading.Thread(target=scheduler, daemon=True).start()
    if os.getenv('LOG_CANARY') == '1':
        threading.Thread(target=canary.run, daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0', 5001), WebhookHandler).serve_forever()
