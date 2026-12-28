import json
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import yaml


ROOT = Path(__file__).resolve().parents[1]


def exercise(folder):
    for name in ('standby', 'alertmanager', 'webhook', 'blackbox'):
        shutil.copytree(ROOT / name, folder / name)
    base = folder / 'standby'
    config = yaml.safe_load((base / 'compose.yml').read_text(encoding='utf8'))
    services = config['services']
    services['prometheus']['ports'] = ['127.0.0.1::9090']
    services['prometheus']['volumes'][2] = './example:/etc/prometheus/watch:ro'
    services['webhook-receiver']['environment'].update(NOTIFY_ROUTES=json.dumps({key: {'url': 'http://site:8000/' + key}
        for key in ('default', 'escalation')}), DASHBOARD_URL='http://site:8000', RUNBOOK_URL='http://site:8000')
    site = '''from http.server import HTTPServer,BaseHTTPRequestHandler
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')
    def do_POST(self):
        print(self.rfile.read(int(self.headers['Content-Length'])),flush=True)
        self.do_GET()
HTTPServer(('0.0.0.0',8000),Handler).serve_forever()'''
    for name in ('central', 'site'):
        services[name] = {'image': 'python:3.12-alpine', 'command': ['python3', '-c', site]}
    groups = [{'targets': [f'http://{host}:8000/'], 'labels': {'service': service, 'module': module}}
              for host, service, module in [('central', 'central-heartbeat', 'heartbeat'), ('site', 'shop', 'http_2xx')]]
    (base / 'example/web.json').write_text(json.dumps(groups))
    (base / 'compose.yml').write_text(yaml.safe_dump(config), encoding='utf8')
    project = 'watch' + uuid.uuid4().hex[:10]

    def compose(*args):
        return subprocess.check_output(['docker', 'compose', '-p', project, '-f', 'compose.yml', *args], cwd=base, text=True)

    def wait(condition, message, seconds=165):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if condition():
                    print('PASS', message, flush=True)
                    return
            except OSError:
                pass
            time.sleep(3)
        raise AssertionError(message)

    def probes():
        with urlopen(query, timeout=5) as response:
            return {row['metric']['service']: row['value'][1] for row in json.load(response)['data']['result']}

    try:
        compose('up', '-d')
        query = 'http://' + compose('port', 'prometheus', '9090').strip() + '/api/v1/query?' + urlencode({'query': 'probe_success'})
        wait(lambda: probes() == {'central-heartbeat': '1', 'shop': '1'}, 'independent probes online')
        compose('stop', 'central')
        wait(lambda: probes() == {'central-heartbeat': '0', 'shop': '1'}, 'business checks continue during central outage')
        wait(lambda: '"status": "firing"' in compose('logs', 'site'), 'independent firing delivered')
        compose('start', 'central')
        wait(lambda: '"status": "resolved"' in compose('logs', 'site'), 'independent recovery delivered')
    except Exception:
        print(compose('logs', '--tail=5'))
        raise
    finally:
        compose('down', '-v')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        exercise(Path(temp))
