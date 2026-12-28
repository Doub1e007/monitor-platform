import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import server


class HeartbeatTest(unittest.TestCase):
    def test_external_agent(self):
        class Receiver(server.WebhookHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.reply(200)

            def do_GET(self):
                if self.path == '/spaced':
                    return self.reply(200, b'{ "status": "ok", "extra": true }')
                super().do_GET()

        received = []
        listener = server.ThreadingHTTPServer(('127.0.0.1', 0), Receiver)
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        self.addCleanup(setattr, server, 'last_heartbeat', server.last_heartbeat)
        endpoint = f'http://127.0.0.1:{listener.server_port}'
        script = Path(__file__).resolve().parents[1] / 'agent/check-heartbeat.sh'
        shell = os.getenv('BASH_BIN') or shutil.which('bash')
        with tempfile.TemporaryDirectory() as folder:
            def run(path='/heartbeat'):
                env = dict(os.environ, NOTIFY_URL=endpoint + '/sink', HEARTBEAT_URL=endpoint + path,
                           HEARTBEAT_FAILURES='2', STATE_DIR='state', NO_PROXY='127.0.0.1')
                source = script.read_text(encoding='utf8')
                if os.name == 'nt':
                    source = 'flock() { return 0; }\n' + source
                return subprocess.run([shell, '-s'], input=source.encode(), cwd=folder, env=env, timeout=15).returncode

            server.last_heartbeat = time.time()
            self.assertEqual(run(), 0)
            self.assertEqual(run('/spaced'), 0)
            server.last_heartbeat = 0
            self.assertEqual(run(), 1)
            self.assertEqual(received, [])
            self.assertEqual(run(), 1)
            self.assertEqual(run(), 1)
            server.last_heartbeat = time.time()
            self.assertEqual(run(), 0)
            self.assertEqual([item['status'] for item in received], ['firing', 'resolved'])

    def test_delivery(self):
        self.addCleanup(setattr, server, 'last_heartbeat', server.last_heartbeat)
        server.last_heartbeat = 0
        listener = server.ThreadingHTTPServer(('127.0.0.1', 0), server.WebhookHandler)
        threading.Thread(target=listener.serve_forever, daemon=True).start()
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        endpoint = f'http://127.0.0.1:{listener.server_port}'
        with self.assertRaises(HTTPError) as failure:
            urlopen(endpoint + '/heartbeat', timeout=2)
        self.assertEqual(failure.exception.code, 503)
        source = Path(__file__).resolve().parents[1] / 'alertmanager'
        config = (source / 'alertmanager.yml').read_text(encoding='utf8')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'test.yml'
            path.write_text(config.replace('http://webhook-receiver:5001', endpoint).replace(
                '/etc/alertmanager/templates', (source / 'templates').as_posix()), encoding='utf8')
            with subprocess.Popen([
                os.environ.get('ALERTMANAGER_BIN', 'alertmanager'), '--config.file=' + str(path),
                '--storage.path=' + temp, '--cluster.listen-address=', '--web.listen-address=127.0.0.1:19193',
            ]) as process:
                try:
                    base = 'http://127.0.0.1:19193'
                    for attempt in range(30):
                        try:
                            urlopen(base + '/-/ready', timeout=2).close()
                            break
                        except URLError:
                            time.sleep(0.2)
                    self.assertIsNone(process.poll())
                    data = json.dumps([{'labels': {'alertname': 'Watchdog', 'severity': 'none'}}]).encode()
                    urlopen(Request(base + '/api/v2/alerts', data, {'Content-Type': 'application/json'}), timeout=2).close()
                    for attempt in range(30):
                        if server.last_heartbeat:
                            break
                        time.sleep(0.2)
                    self.assertEqual(urlopen(endpoint + '/heartbeat', timeout=2).status, 200)
                    server.last_heartbeat -= 181
                    with self.assertRaises(HTTPError) as expired:
                        urlopen(endpoint + '/heartbeat', timeout=2)
                    self.assertEqual(expired.exception.code, 503)
                finally:
                    process.terminate()


if __name__ == '__main__':
    unittest.main()
