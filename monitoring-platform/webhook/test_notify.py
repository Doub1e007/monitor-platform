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

    def test_fallback_recovery_and_no_duplicates(self):
        alert = {'status': 'firing', 'labels': {'alertname': 'HostDown', 'severity': 'critical'}}
        original = self.gateway.routes['default']
        self.gateway.routes['default'] = {'url': self.sink + '/offline'}
        self.post({'alerts': [alert]})
        self.post({'alerts': [alert]})
        self.assertEqual([item[0] for item in self.received], ['/offline'] * 3 + ['/escalation'])
        self.assertEqual(self.gateway.pending, 0)
        incident = self.received[-1][1]['id']
        self.assertEqual(acknowledge(self.path, incident, 'ops', '排查网络中'), 1)
        self.assertEqual(acknowledge(self.path, incident, 'second'), 0)
        self.gateway.routes['default'] = original
        alert['status'] = 'resolved'
        self.post({'alerts': [alert]})
        self.assertEqual([item[0] for item in self.received[-2:]], ['/default', '/escalation'])
        self.assertEqual(acknowledge(self.path, incident), 0)

    def test_slow_delivery_does_not_block_metrics(self):
        started, release = threading.Event(), threading.Event()

        def blocked(channel, event):
            started.set()
            return release.wait(5)

        event = {'id': 'slow', 'status': 'firing', 'labels': {}, 'text': 'test'}
        with patch('notify.send', side_effect=blocked):
            job = threading.Thread(target=self.gateway.notify, args=(event,))
            job.start()
            try:
                self.assertTrue(started.wait(2))
                with urlopen(self.base + '/metrics', timeout=1) as response:
                    self.assertIn(b'notification_pending_deliveries 1', response.read())
            finally:
                release.set()
                job.join(5)
        self.assertEqual(self.gateway.pending, 0)

    def test_outage_restart(self):
        alert = {'status': 'firing', 'labels': {'alertname': 'ServiceDown', 'severity': 'critical'}}
        with patch('notify.send', return_value=False) as sender, self.assertRaises(HTTPError):
            self.post({'alerts': [alert]})
        self.assertEqual(sender.call_count, 2)
        self.assertEqual(self.gateway.pending, 2)
        self.gateway.db.close()
        restarted = Gateway(self.gateway.routes, self.path)
        self.addCleanup(restarted.db.close)
        with patch('notify.time.time', return_value=2**32):
            restarted.escalate()
        self.assertEqual(restarted.pending, 0)
        self.assertEqual(self.received[0][0], '/default')

    def test_group_committed_before_first_http_request(self):
        alerts = [dict(status='firing',labels=dict(alertname='Down',hostname=host)) for host in ('api','db','web')]
        counts = []
        def send(channel,event):
            counts.append(self.gateway.pending)
            return True
        with patch('notify.send',side_effect=send):
            self.post({'alerts':alerts})
        self.assertEqual(counts,[3,2,1])

    def test_demo_does_not_suppress_real_delivery(self):
        event = dict(id='first',status='firing',text='test',labels={'severity':'critical'})
        demo = Gateway(None,self.path)
        self.addCleanup(demo.db.close)
        with patch('builtins.print'):
            demo.notify(event)
        self.assertEqual(acknowledge(self.path,'first','demo-user'),1)
        self.assertTrue(self.gateway.notify(event))
        self.assertEqual(len(self.received),1)
        self.assertIsNotNone(self.gateway.db.execute('SELECT due FROM incidents').fetchone()[0])
        self.assertEqual(acknowledge(self.path,'first','operator'),1)

    def test_resolved_cancels_stale_retries(self):
        alert = {'status': 'firing', 'labels': {'alertname': 'ServiceDown', 'severity': 'critical'}}
        with patch('notify.send', return_value=False), self.assertRaises(HTTPError):
            self.post({'alerts': [alert]})
        self.post({'alerts': [dict(alert, status='resolved')]})
        self.post({'alerts': [alert]})
        self.gateway.escalate()
        self.assertEqual([body['status'] for path, body in self.received], ['resolved'])
