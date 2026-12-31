"""Isolated Grafana, Alertmanager, incident store and operations UI integration."""
import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen
import uuid

import yaml


ROOT = Path(__file__).resolve().parents[1]


def exercise(folder):
    name = 'desk' + uuid.uuid4().hex[:10]
    password = secrets.token_hex(20)
    for source in ('webhook', 'alertmanager', 'trading'):
        shutil.copytree(ROOT / source, folder / source)
    (folder / 'deploy').mkdir()
    shutil.copyfile(ROOT / 'deploy/inventory.py', folder / 'deploy/inventory.py')
    (folder / 'reports').mkdir()
    (folder / 'reports/daily-2026-12-28.json').write_text(json.dumps(dict(time='2026-12-28', summary={'异常项':1},
        rows=[{'section':'主机采集', 'status':'异常', 'detail':'测试主机 web-02 未上报'}])), encoding='utf8')
    (folder / 'prometheus/targets').mkdir(parents=True)
    (folder / 'prometheus/inventory.json').write_text(json.dumps([dict(hostname='web-02', env='test', project='shop',
        team='ops', region='east', role='web', node='web-02:9100', cadvisor='web-02:8080', services=['web'])]))
    (folder / 'prometheus/targets/business.json').write_text(json.dumps([{'targets':['https://shop.example.org/'],
        'labels':dict(env='test', project='shop', service='shop', team='ops')}]))
    original = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf8'))['services']
    services = {key: original[key] for key in ('ops-console', 'webhook-receiver')}
    for key, service in services.items():
        service.pop('networks')
        service.pop('container_name', None)
        service.update(restart='no', environment={'NOTIFY_MODE':'demo'},
                       ports=['127.0.0.1::8090' if key == 'ops-console' else '127.0.0.1::5001'])
    services['grafana'] = {'image': original['grafana']['image'], 'environment': {
        'GF_SECURITY_ADMIN_PASSWORD': password, 'GF_ANALYTICS_REPORTING_ENABLED':'false',
        'GF_ANALYTICS_CHECK_FOR_UPDATES':'false', 'GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES':'false'}}
    services['alertmanager'] = {'image': original['alertmanager']['image'], 'volumes':['./alertmanager:/etc/alertmanager:ro'],
        'command':['--config.file=/etc/alertmanager/alertmanager.yml','--cluster.listen-address='], 'ports':['127.0.0.1::9093']}
    (folder / 'compose.yml').write_text(yaml.safe_dump({'services': services, 'volumes': {'notification-state': {}}}), encoding='utf8')

    def compose(*args):
        return subprocess.check_output(['docker', 'compose', '-p', name, *args], cwd=folder, text=True).strip()

    def call(path, data=None, host=None):
        headers = {'Content-Type':'application/json'}
        if not host:
            headers.update({'Authorization':'Basic '+base64.b64encode(('admin:'+password).encode()).decode(), 'X-Ops-Request':'desk'})
        with urlopen(Request((host or desk)+path, headers=headers, data=json.dumps(data).encode() if data is not None else None), timeout=12) as response:
            return json.load(response)

    try:
        compose('up', '-d')
        desk = 'http://' + compose('port','ops-console','8090')
        gateway = 'http://' + compose('port','webhook-receiver','5001')
        manager = 'http://' + compose('port','alertmanager','9093')
        for attempt in range(45):
            try:
                assert call('/api/overview')['user']['role'] == 'Admin'
                break
            except OSError:
                if attempt == 44:
                    raise
                time.sleep(2)
        print('PASS Grafana authentication and organization role', flush=True)
        assert call('/api/trading')['status'] == 'ok'
        assert call('/api/trading?scenario=dual_writer')['status'] == 'p0'
        assert call('/api/trading?scenario=stale_ledger')['status'] == 'unknown'
        assert call('/api/overview')['counts'].get('open', 0) == 0
        print('PASS isolated trading rehearsal does not create real incidents', flush=True)
        payload = json.dumps([{'labels':{'alertname':'Watchdog','severity':'none'}}]).encode()
        with urlopen(Request(manager + '/api/v2/alerts', payload, {'Content-Type':'application/json'}), timeout=5):
            pass
        for attempt in range(30):
            try:
                assert call('/heartbeat',host=gateway)['status']=='ok'
                break
            except OSError:
                if attempt == 29:
                    raise
                time.sleep(1)
        print('PASS real Alertmanager Watchdog reached gateway',flush=True)
        alerts = [dict(status='firing', labels=dict(alertname=title, hostname='web-02', env='test', team='ops', severity='critical'),
                       annotations={'summary':'测试事件，未向外发送通知'}) for title in ('HostDown','LogSourceSilent','BusinessSlow')]
        call('/alert', {'alerts':alerts}, gateway)
        info = call('/api/overview')
        assert info['counts']['open']==3
        endpoint = '/api/incidents/' + info['incidents'][0]['id']
        assert call(endpoint,dict(action='ack'))['owner']=='admin'
        assert call(endpoint,dict(action='note',message='test'))['timeline'][0]['action']=='note'
        result = call(endpoint,dict(action='silence',message='test maintenance',minutes=15))
        assert result['timeline'][0]['action']=='silence'
        windows = call('/api/v2/silences',host=manager)
        assert len(windows)==1 and all(not item['isRegex'] for item in windows[0]['matchers'])
        assert len(call('/api/audit'))==3
        assert call('/api/reports/daily-2026-12-28.json')['time']=='2026-12-28'
        data = call('/api/assets')
        data['hosts'][0]['team']='platform'
        data['reason']='test'
        assert call('/api/changes',data)['author']=='admin'
        assert call('/api/assets')['hosts'][0]['team']=='ops'
        print('PASS claim, note, exact maintenance window, audit, reports and reviewed change export',flush=True)
        if os.getenv('OPS_BROWSER_TEST') == '1':
            subprocess.run(['node',str(ROOT / 'tests/console.cjs'),desk], input=password, text=True, check=True,timeout=120)
        call('/alert',{'alerts':[dict(alert,status='resolved') for alert in alerts]},gateway)
        assert call('/api/overview')['counts']['resolved']==3
        print('PASS automatic resolution',flush=True)
    finally:
        compose('down','-v')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory))
