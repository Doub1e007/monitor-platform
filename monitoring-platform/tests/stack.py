"""Isolated end-to-end test. Requires Docker Compose, PyYAML and Python 3."""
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


def prepare(folder):
    for name in ('nginx', 'blackbox', 'webhook', 'loki', 'alloy', 'prometheus'):
        shutil.copytree(ROOT / name, folder / name)
    config = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf8'))
    services = {name: config['services'][name] for name in ('nginx', 'prometheus', 'blackbox', 'webhook-receiver', 'loki', 'alloy')}
    for service in services.values():
        service.pop('container_name', None)
        service.pop('networks')
        service.pop('ports')
        service.pop('extra_hosts', None)
        service['volumes'] = [mount.replace('/var/log/nginx:', 'test-logs:', 1) for mount in service['volumes'] if 'docker.sock' not in mount]
    services['prometheus']['ports'] = ['127.0.0.1::9090']
    services['nginx']['volumes'][0] = './nginx:/test:ro'
    services['nginx']['volumes'][1] = {'type': 'volume', 'source': 'test-logs', 'target': '/var/log/nginx', 'volume': {'nocopy': True}}
    services['nginx']['command'] = ['nginx', '-c', '/test/nginx.conf', '-g', 'daemon off;']
    gateway = services['webhook-receiver']
    gateway['environment'] = {'LOG_CANARY': '1', 'NOTIFY_MODE': 'demo'}
    gateway['volumes'].append('test-logs:/signals')
    gateway['command'] = ['sh', '-c', 'python3 -u /app/server.py | while read -r line; do echo "$$line"; if ! test -f /signals/pause; then echo "$$line" >> /signals/stdout; fi; done']
    (folder / 'alloy/docker.alloy').write_text('''loki.source.file "stdout" {
        targets = [{__path__ = "/var/log/nginx/stdout", job = "docker", compose_service = "webhook-receiver"}]
        file_match {
            enabled = true
            sync_period = "3s"
        }
        forward_to = [loki.write.default.receiver]
    }\n''', encoding='utf8')
    path = folder / 'prometheus/prometheus.yml'
    prom = yaml.safe_load(path.read_text(encoding='utf8'))
    prom['global'].update(scrape_interval='3s', scrape_timeout='2s', evaluation_interval='3s')
    prom.pop('alerting')
    prom['scrape_configs'] = [job for job in prom['scrape_configs'] if job['job_name'] in ('business-http', 'platform')]
    path.write_text(yaml.safe_dump(prom), encoding='utf8')
    (folder / 'compose.yaml').write_text(yaml.safe_dump({'services': services, 'volumes': dict(config['volumes'], **{'test-logs': {}})}), encoding='utf8')


def test(folder):
    prepare(folder)
    project = 'ops' + uuid.uuid4().hex[:10]

    def compose(*args):
        return subprocess.check_output(['docker', 'compose', '-p', project, *args], cwd=folder, text=True)

    def wait(expression, expected, timeout=105):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                with urlopen(base + urlencode({'query': expression}), timeout=5) as response:
                    samples = json.load(response)['data']['result']
                values = sorted(float(item['value'][1]) for item in samples)
                if values == expected:
                    print('PASS', expression, expected, flush=True)
                    return
            except OSError:
                pass
            time.sleep(2)
        raise AssertionError(expression + ' timeout: ' + str(locals().get('values')))

    def change(directive):
        path.write_text(original.replace('location / {', 'location / { ' + directive), encoding='utf8')
        compose('exec', '-T', 'nginx', 'nginx', '-c', '/test/nginx.conf', '-s', 'reload')

    try:
        compose('up', '-d')
        base = 'http://' + compose('port', 'prometheus', '9090').strip() + '/api/v1/query?'
        path = folder / 'nginx/nginx.conf'
        original = path.read_text(encoding='utf8')
        business = 'count(ALERTS{alertname="BusinessUnavailable",alertstate="firing"}) or vector(0)'
        silent = 'count(ALERTS{alertname="LogSourceSilent",source="docker",alertstate="firing"}) or vector(0)'
        wait('probe_success', [1])
        wait('count(log_canary_last_success_seconds > 0)', [2])
        compose('exec', '-T', 'webhook-receiver', 'touch', '/signals/pause')
        change('return 502;')
        wait('probe_http_status_code', [502])
        wait(business, [1])
        change('return 200 "wrong content";')
        wait('probe_http_status_code', [200])
        wait('probe_success', [0])
        change('')
        wait('probe_success', [1])
        wait(business, [0])
        wait(silent, [1], 160)
        wait('count(log_canary_last_success_seconds{source="nginx"} > time()-90)', [1])
        compose('exec', '-T', 'webhook-receiver', 'rm', '/signals/pause')
        wait(silent, [0])
    except Exception:
        print(compose('logs', '--tail=6'))
        raise
    finally:
        compose('down', '-v')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        test(Path(temp))
