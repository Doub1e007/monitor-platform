"""Test file collection and token forwarding with synthetic logs, no host Docker socket."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import urlopen
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'webhook'))
from canary import Canary


def prepare(folder):
    for item in ('alloy','loki'):
        shutil.copytree(ROOT / item, folder / item)
    shutil.copyfile(ROOT/'agent/extra.alloy', folder/'alloy/extra.alloy')
    (folder/'alloy/docker.alloy').write_text('''loki.source.file "test_heartbeat" {
      targets = [{__path__ = "/host-logs/heartbeat", job = "docker", compose_service = "log-heartbeat"}]
      forward_to = [loki.write.default.receiver]
    }
    ''',encoding='utf8')
    for name in ('data','app'):
        (folder/name).mkdir()
    (folder/'token').write_text('test-only',encoding='utf8')
    (folder/'data/heartbeat').write_text('monitor-canary-agent\n',encoding='utf8')
    (folder/'data/syslog').write_text('test system message\n',encoding='utf8')
    (folder/'app/payment.log').write_text('2026-01-01 Payment failed\n  at checkout\n  at retry\n',encoding='utf8')
    old = b'previously-collected\n'
    (folder/'data/access.log').write_bytes(old+b'new-access\n')
    (folder/'positions.yaml').write_text(f'positions:\n  /var/log/nginx/access.log: "{len(old)}"\n',encoding='utf8')
    proxy = '''import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
class Proxy(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.headers.get('Authorization') != 'Bearer test-only' or self.path != '/loki/api/v1/push':
            return self.send_error(403)
        body = self.rfile.read(int(self.headers['Content-Length']))
        connection = http.client.HTTPConnection('loki:3100',timeout=5)
        connection.request('POST',self.path,body,{'Content-Type':self.headers['Content-Type']})
        response = connection.getresponse()
        self.send_response(response.status)
        self.end_headers()
        self.wfile.write(response.read())
        connection.close()
ThreadingHTTPServer(('0.0.0.0',8000),Proxy).serve_forever()'''
    agent = yaml.safe_load((ROOT/'agent/logs.compose.yml').read_text(encoding='utf8'))['services']['alloy']
    agent.update(restart='no',volumes=['./alloy:/etc/monitor-alloy:ro','./token:/run/secrets/loki-token:ro',
        './data:/host-logs:ro','./data:/var/log/nginx:ro','./app:/app-logs:ro',
        'positions:/positions','./positions.yaml:/positions/positions.yaml:ro'])
    agent['environment'].update(LOKI_PUSH_URL='http://proxy:8000/loki/api/v1/push',LOG_HOSTNAME='test-01',
                                LOG_ENV='test',LOG_TEAM='ops',LOG_PROJECT='shop',LOG_REGION='east')
    services = {'agent':agent,'proxy':{'image':'python:3.12-alpine','command':['python3','-c',proxy]},
                'loki':{'image':'grafana/loki:3.2.1','ports':['127.0.0.1::3100'],
                        'volumes':['./loki:/test:ro','logs:/loki'],'command':['-config.file=/test/config.yml']}}
    (folder/'compose.yml').write_text(yaml.safe_dump(dict(services=services,volumes={'logs':{},'positions':{}})), encoding='utf8')


def exercise(folder):
    project = 'ship' + uuid.uuid4().hex[:10]
    prepare(folder)

    def compose(*args):
        return subprocess.check_output(['docker','compose','-p',project,*args],cwd=folder,text=True).strip()

    def records():
        query = '{hostname="test-01",team="ops",project="shop",env="test",region="east"}'
        with urlopen(base+'/loki/api/v1/query_range?'+urlencode({'query':query}),timeout=5) as response:
            rows = json.load(response)['data']['result']
        return [(row['stream']['job'],line) for row in rows for stamp,line in row['values']]

    try:
        compose('up','-d')
        base = 'http://' + compose('port','loki','3100')
        canary = Canary(loki=base)
        lines = []
        for attempt in range(45):
            try:
                lines = records()
                if {job for job,line in lines} == {'docker','application','system','nginx'} and canary.active_agents()=={'test-01'}:
                    break
            except OSError:
                pass
            time.sleep(2)
        assert canary.active_agents()=={'test-01'}, lines
        assert ('system','test system message') in lines, lines
        assert any(job=='application' and 'Payment failed' in line and 'at retry' in line for job,line in lines),lines
        print('PASS: authenticated writes, labels, system logs, multiline application logs and remote heartbeat',flush=True)
        assert [line for job,line in lines if job=='nginx']==['new-access'],lines
        print('PASS: imported legacy Nginx file offset without replay',flush=True)
        compose('stop','agent')
        with (folder/'data/access.log').open('ab') as output:
            output.write(b'after-restart\n')
        compose('start','agent')
        for attempt in range(20):
            lines = records()
            if ('nginx','after-restart') in lines:
                break
            time.sleep(2)
        assert sorted(line for job,line in lines if job=='nginx')==['after-restart','new-access'],lines
        print('PASS: continued at persisted offset after restart',flush=True)
    except Exception:
        print(compose('logs','--tail=12','agent','proxy'))
        raise
    finally:
        compose('down','-v')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        exercise(Path(temp))
