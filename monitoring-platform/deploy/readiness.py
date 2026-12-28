import json
import os
import sys
import time
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


def query(expression):
    base = os.getenv('PROMETHEUS_URL', 'http://127.0.0.1:9090').rstrip('/')
    with urlopen(base + '/api/v1/query?' + urlencode({'query': expression}), timeout=5) as response:
        result = json.load(response)
    if result['status'] != 'success' or result.get('warnings'):
        raise ValueError('查询不完整')
    return {(item['metric']['job'], item['metric']['instance']): float(item['value'][1])
            for item in result['data']['result']}


def failures(hosts):
    targets = query('up')
    required = {('prometheus', 'localhost:9090'), ('inventory', 'node-exporter:9100')}
    required.update(('platform', endpoint) for endpoint in (
        'alertmanager:9093', 'loki:3100', 'grafana:3000', 'alloy:9080', 'webhook-receiver:5001'))
    for host in hosts:
        required.add(('node-exporter', host['node']))
        if 'cadvisor' in host:
            required.add(('cadvisor', host['cadvisor']))
    missing = [f'{job}/{address}' for job, address in sorted(required) if targets.get((job, address)) != 1]
    probes = query('probe_success{job="business-http"}')
    path = Path(__file__).resolve().parents[1] / 'prometheus/targets/business.json'
    expected = {('business-http', url) for group in json.loads(path.read_text(encoding='utf8')) for url in group['targets']}
    if not expected:
        missing.append('缺少业务探测目标')
    for key in expected:
        if targets.get(key) != 1 or key not in probes:
            missing.append('探测采集失败：' + key[1])
        elif probes[key] != 1:
            print('业务异常（探测正常运行）：' + key[1], file=sys.stderr)
            if os.getenv('STRICT_MODE') == '1':
                missing.append(key[1])
    inventory = query('count by(job,instance) (inventory_target_expected{job="inventory"} == 1)')
    if inventory.get(('inventory', 'node-exporter:9100')) != sum(1 + ('cadvisor' in host) for host in hosts):
        missing.append('清单指标缺失')
    if os.getenv('STRICT_MODE') == '1':
        for host in hosts:
            if host.get('logs') and not query('log_agent_recent{job="platform",hostname="' + host['hostname'] + '"} == 1'):
                missing.append('远端日志缺失：' + host['hostname'])
        if os.getenv('DEPLOY_ENV') == 'production':
            for label, expr in [('出站通知', 'notification_demo_mode{job="platform"} == 0'),
                                ('队列调度', 'time() - notification_scheduler_last_run_seconds{job="platform"} <= 120'),
                                ('通知队列', 'notification_pending_deliveries{job="platform"} == 0'),
                                ('告警心跳', 'time() - webhook_last_heartbeat_timestamp_seconds{job="platform"} < 180')]:
                if not query(expr):
                    missing.append(label + '未就绪')
        for source in ('nginx', 'docker'):
            recent = query(f'time() - log_canary_last_success_seconds{{job="platform",source="{source}"}} <= 120')
            if not recent:
                missing.append('日志心跳缺失：' + source)
    return missing


def main():
    path = Path(__file__).resolve().parents[1] / 'prometheus/inventory.json'
    hosts = json.loads(path.read_text(encoding='utf-8'))
    for attempt in range(19):
        try:
            problems = failures(hosts)
            if not problems:
                return 0
        except (HTTPException, OSError, ValueError, KeyError, TypeError, IndexError) as error:
            problems = ['Prometheus 查询失败：' + type(error).__name__]
        if attempt < 18:
            time.sleep(5)
    print('未就绪：' + '、'.join(problems), file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
