import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
from notify import Gateway, acknowledge


class Sink(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.received.append((self.path, body))
        self.send_response(502 if self.path == '/offline' else 200)
        self.end_headers()
        self.wfile.write(b'{"errcode":42}' if self.path == '/bad' else b'{"ok":true}')

    def log_message(self, *args):
        pass


class NotificationTest(unittest.TestCase):
    def listen(self, handler):
        listener = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        listener.received = self.received
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        return f'http://127.0.0.1:{listener.server_port}'

    def setUp(self):
        self.received = []
        self.sink = self.listen(Sink)
        self.base = self.listen(server.WebhookHandler)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'state.db'
        routes = {key: {'url': self.sink + '/' + key} for key in ('prod/api', 'prod/ops', 'default', 'escalation')}
        self.gateway = Gateway(routes, self.path)
        self.addCleanup(self.gateway.db.close)
        original = server.gateway
        self.addCleanup(setattr, server, 'gateway', original)
        server.gateway = self.gateway

    def post(self, payload):
        with urlopen(Request(self.base + '/alert', json.dumps(payload).encode()), timeout=6) as response:
            self.assertEqual(response.status, 200)

    def test_route_ack_escalate_recover(self):
        alerts = [{'status': 'firing', 'labels': {'alertname': 'HostDown', 'team': team, 'severity': 'critical', 'env': 'prod'}} for team in ('api', 'ops')]
        self.post({'alerts': alerts})
        self.post({'alerts': alerts})
        self.assertEqual([item[0] for item in self.received], ['/prod/api', '/prod/ops'])
        self.assertEqual(acknowledge(self.path, self.received[0][1]['id']), 1)
        with patch('notify.time.time', return_value=2**32):
            self.gateway.escalate()
            self.gateway.escalate()
        self.assertEqual(self.received[-1][1]['labels']['team'], 'ops')
        for alert in alerts:
            alert['status'] = 'resolved'
        self.post({'alerts': alerts})
        self.assertEqual([item[0] for item in self.received[2:]], ['/escalation', '/prod/api', '/prod/ops', '/escalation'])
        self.assertEqual(self.received[-1][1]['status'], 'resolved')
        self.post({'text': '每日巡检'})
        self.assertEqual(self.received[-1][1]['text'], '每日巡检')

    def test_failure(self):
        for path in ('/bad', '/offline'):
            self.gateway.routes['default'] = {'type': 'wecom', 'url': self.sink + path}
            with self.assertRaises(HTTPError) as failure:
                self.post({'text': 'report'})
            self.assertEqual(failure.exception.code, 503)
        self.assertEqual(len(self.received), 6)
        self.assertEqual(self.gateway.failed, 2)
        with self.assertRaises(ValueError):
            Gateway({}, self.path)
