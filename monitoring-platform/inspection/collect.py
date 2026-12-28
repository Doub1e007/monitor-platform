import json
import math
import os
import tarfile
from datetime import timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
ENDPOINTS = {
    'PROMETHEUS': 'http://127.0.0.1:9090',
    'LOKI': 'http://127.0.0.1:3100',
    'ALERTMANAGER': 'http://127.0.0.1:9093',
}
QUERIES = {
    'business': 'probe_success{job="business-http"} or up{job="business-http"} == 0',
    'expected': 'inventory_business_expected{job="inventory"}',
    'logs': 'time() - log_canary_last_success_seconds{job="platform"}',
    'agents': 'log_agent_recent{job="platform"}',
    'backup': '{job="inventory",__name__=~"monitoring_backup_.*"}',
    'demo': 'notification_demo_mode{job="platform"}',
    'up': 'up{job=~"node-exporter|cadvisor|platform|inventory|prometheus"}',
    'cpu': '100 - avg by(hostname) (rate(node_cpu_seconds_total{job="node-exporter",mode="idle"}[5m])) * 100',
    'memory': '100 * (1 - node_memory_MemAvailable_bytes{job="node-exporter"} / node_memory_MemTotal_bytes{job="node-exporter"})',
    'disk': '100 * (1 - node_filesystem_avail_bytes{job="node-exporter",fstype!~"tmpfs|overlay|squashfs|iso9660"} / node_filesystem_size_bytes{job="node-exporter"})',
    'containers': 'count by(hostname,container) (container_last_seen{job="cadvisor",container!=""})',
    'heartbeat': 'time() - webhook_last_heartbeat_timestamp_seconds{job="platform"}',
}
LOGS = {
    'Nginx 请求': '{job="nginx",logtype="access"} != "monitor-canary-" != "Blackbox Exporter"',
    'Nginx 5xx': '{job="nginx",logtype="access"} != "monitor-canary-" != "Blackbox Exporter" | json status="status" | status >= 500 | __error__=""',
    'Docker 日志': '{job="docker"} != "monitor-canary-"',
    'ERROR/FATAL 匹配行': '{job="docker"} |~ "(?i)\\\\b(ERROR|FATAL)\\\\b"',
}


def request(source, path, params):
    base = os.environ.get(source + '_URL', ENDPOINTS[source]).rstrip('/')
    with urlopen(base + path + '?' + urlencode(params), timeout=8) as response:
        return json.load(response)


def query(source, expression, timestamp):
    path = '/api/v1/query' if source == 'PROMETHEUS' else '/loki/api/v1/query'
    payload = request(source, path, {'query': expression, 'time': timestamp})
    if payload['status'] != 'success' or payload.get('warnings'):
        raise ValueError('查询结果不完整')
    if payload['data']['resultType'] == 'matrix' and expression.startswith('probe_success{'):
        return [(item['metric'], item['values']) for item in payload['data']['result']]
    if payload['data']['resultType'] != 'vector':
        raise ValueError('查询结果类型不匹配')
    samples = []
    for item in payload['data']['result']:
        labels, value = item['metric'], float(item['value'][1])
        if not isinstance(labels, dict) or not math.isfinite(value):
            raise ValueError('无效指标')
        samples.append((labels, value))
    return samples


def yesterday(now):
    end = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=1)
    return start.date().isoformat(), int(end.timestamp()), int(end.timestamp() - start.timestamp())


def availability(samples, seconds, interval=15):
    expected = seconds // interval
    by_time = {}
    for stamp, value in samples:
        stamp, value = float(stamp), float(value)
        if math.isfinite(stamp) and value in (0, 1):
            by_time[stamp] = min(value, by_time.get(stamp, value))
    values = sorted(by_time.items())
    count = len(values)
    failed = consecutive = longest = 0
    previous = None
    for stamp, value in values:
        if previous is not None and stamp - previous > interval * 1.5:
            consecutive = 0
        previous = stamp
        if value == 0:
            failed += 1
            consecutive += 1
            longest = max(longest, consecutive)
        else:
            consecutive = 0
    return {'expected': expected, 'observed': count, 'coverage': min(1, count / expected),
            'availability': (count-failed)/count if count else None, 'failed_seconds': failed * interval,
            'unknown_seconds': max(0, seconds-count*interval), 'longest_failure_seconds': longest * interval}


def backup_status(folder, now):
    latest = max(folder.glob('monitoring-config.*.tar.gz'), key=lambda path: path.stat().st_mtime, default=None)
    if not latest:
        return '异常', '未找到平台配置备份'
    age = (int(now.timestamp()) - int(latest.stat().st_mtime)) / 3600
    with tarfile.open(latest, 'r:gz') as archive:
        names = set(archive.getnames())
    if not {'docker-compose.yml', 'prometheus/inventory.json'} <= names:
        return '异常', f'{latest.name} 缺少编排文件或主机清单'
    return ('正常' if 0 <= age <= 26 else '异常'), f'{latest.name} · 距今 {age:.1f} 小时'


def collect(now, hosts, folder):
    day, end, seconds = yesterday(now)
    report = {'time': now.astimezone().isoformat(timespec='seconds'), 'day': day, 'rows': [], 'hosts': []}

    def add(section, status, detail):
        report['rows'].append({'section': section, 'status': status, 'detail': detail})

    def attempt(name, function, *args):
        try:
            return function(*args)
        except (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError, tarfile.TarError, EOFError) as error:
            add(name, '未知', f'检查失败：{type(error).__name__}')
            return None

    def prom(expression, timestamp=None):
        return query('PROMETHEUS', expression, timestamp if timestamp is not None else int(now.timestamp()))

    results = {name: attempt(name, prom, expr) or [] for name, expr in QUERIES.items()}
    if results['demo'] and results['demo'][0][1] == 1:
        add('通知', '异常', '演示模式，未向值班人员发送通知')
    ages = {labels['source']: value for labels, value in results['logs']}
    for source in ('nginx', 'docker'):
        age = ages.get(source)
        if age is None:
            add('日志链路', '未知', source + ' 缺少心跳指标')
        else:
            add('日志链路', '正常' if 0 <= age <= 120 else '异常', f'{source} · 最近成功距今 {age:.0f} 秒' if age < now.timestamp() else source + ' 未收到心跳')
    metrics = {labels['__name__']: value for labels, value in results['backup']}
    enabled = metrics.get('monitoring_backup_remote_enabled')
    if enabled is None:
        add('异地备份', '未知', '缺少备份状态，请检查备份任务及 textfile 采集')
    elif enabled == 0:
        add('异地备份', '统计', '未启用')
    else:
        last = metrics.get('monitoring_backup_remote_last_success_seconds', 0)
        age = (now.timestamp() - last) / 3600
        ok = metrics.get('monitoring_backup_remote_success') == 1 and last and 0 <= age <= 26
        add('异地备份', '正常' if ok else '异常', ('最近一次同步校验成功' if ok else '同步失败或超时') + (f' · 上次成功距今 {age:.1f} 小时' if last else ' · 无成功记录'))
    if metrics.get('monitoring_backup_local_success') == 0:
        add('配置备份', '异常', '最近一次本地打包失败')
    history = attempt('昨日业务', prom, f'probe_success{{job="business-http"}}[{seconds}s]', end - 0.001)
    series = {}
    for labels, samples in history or []:
        series.setdefault(labels['instance'], []).extend(samples)
    current = {labels['instance']: value for labels, value in results['business']}
    expected = {labels['address'] for labels, value in results['expected'] if value == 1}
    if not expected:
        add('业务探测', '未知', '预期业务清单指标缺失，请检查清单同步')
    report['business'] = {}
    for target in sorted(expected | current.keys() | series.keys()):
        if target in expected and target not in current:
            add('业务探测', '未知', target + ' 预期目标未采集')
        if target in current:
            ok = current[target] == 1
            add('业务探测', '正常' if ok else '异常', target + (' 可用' if ok else ' 失败'))
        stats = attempt('昨日业务', availability, series.get(target, []), seconds)
        if not stats:
            continue
        report['business'][target] = stats
        count = stats['observed']
        rate = stats['availability']
        verdict = '无法判定' if count != stats['expected'] else ('达标' if rate >= 0.999 else '未达标')
        text = f"{target} · 覆盖率 {stats['coverage']:.2%}（{count}/{stats['expected']}）· 未知 {stats['unknown_seconds']} 秒"
        if rate is not None:
            text += f" · 采样可用率 {rate:.2%} · 估计故障 {stats['failed_seconds']} 秒，最长 {stats['longest_failure_seconds']} 秒"
        add('昨日业务', '统计' if count == stats['expected'] else '未知', text + ' · 99.9% 目标' + verdict)
    targets = {(labels.get('job'), labels.get('instance'), labels.get('hostname')): value
               for labels, value in results['up']}
    platform_ok = 0
    for job, endpoints in {'platform': ['alertmanager:9093', 'grafana:3000', 'loki:3100', 'alloy:9080', 'webhook-receiver:5001'],
                           'inventory': ['node-exporter:9100'], 'prometheus': ['localhost:9090']}.items():
        for endpoint in endpoints:
            value = targets.get((job, endpoint, None))
            if value != 1:
                add('平台采集', '异常' if value == 0 else '未知', f'{job} · {endpoint} 抓取失败或目标缺失')
            else:
                platform_ok += 1
    if platform_ok:
        add('平台采集', '统计', f'当前可抓取 {platform_ok}/7 个平台目标')
    heartbeat = results['heartbeat']
    if heartbeat and 0 <= heartbeat[0][1] < now.timestamp() - 1:
        age = heartbeat[0][1]
        add('告警心跳', '正常' if 0 <= age < 180 else '异常', f'距上次心跳 {age:.0f} 秒')
    else:
        add('告警心跳', '未知', '没有可用心跳')

    for host in hosts:
        name = host['hostname']
        if host.get('logs'):
            seen = any(labels.get('hostname') == name and status == 1 for labels, status in results['agents'])
            add('远端日志', '正常' if seen else '未知', name + (' 心跳正常' if seen else ' 未检测到日志心跳'))
        online = targets.get(('node-exporter', host['node'], name))
        row = {'主机': name, '环境 / 项目': host['env'] + ' / ' + host['project'], '团队': host['team'],
               '主机采集': {1: '在线', 0: '失败'}.get(online, '缺失')}
        if online != 1:
            add(name, '异常' if results['up'] else '未知', 'Node Exporter ' + row['主机采集'])
        for key, label, limit in [('cpu', 'CPU', 90), ('memory', '内存', 85), ('disk', '最高磁盘', 90)]:
            samples = [(value, labels.get('mountpoint', '')) for labels, value in results[key]
                       if labels.get('hostname') == name and math.isfinite(value)]
            row[label] = '—'
            if online == 1 and samples:
                value, mount = max(samples)
                row[label] = f'{value:.1f}% {mount}'.strip()
                if value > limit:
                    add(name, '异常', f'{label} {row[label]}，超过 {limit}%')
            elif online == 1:
                add(name, '未知', label + ' 无有效样本')
        row['预期服务在线'] = '未配置'
        if 'cadvisor' in host:
            available = {labels['container'] for labels, count in results['containers']
                         if labels.get('hostname') == name and labels.get('container') and count > 0}
            expected = set(host.get('services', []))
            if targets.get(('cadvisor', host['cadvisor'], name)) != 1 or (expected and not available):
                row['预期服务在线'] = '未知'
                add(name, '未知', '检查 cAdvisor 状态及容器标签，无法判断服务状态')
            elif expected:
                row['预期服务在线'] = f'{len(expected & available)}/{len(expected)}'
                if expected - available:
                    add(name, '异常', '未发现服务：' + '、'.join(sorted(expected - available)))
        report['hosts'].append(row)

    def current_alerts():
        alerts = request('ALERTMANAGER', '/api/v2/alerts', {'active': 'true', 'silenced': 'false', 'inhibited': 'false', 'unprocessed': 'false'})
        return [alert['labels'] for alert in alerts if alert['labels']['alertname'] != 'Watchdog']

    alerts = attempt('当前告警', current_alerts)
    if alerts is not None:
        add('当前告警', '统计' if alerts else '正常', f'{len(alerts)} 条未静默、未抑制告警')
        for labels in alerts:
            add('告警明细', '异常', ' · '.join(labels[key] for key in ('severity', 'alertname', 'hostname', 'instance', 'container', 'mountpoint') if key in labels))

    history = 'count(max_over_time(ALERTS{alertstate="firing",alertname!="Watchdog"}[%ds])) or (sum(count_over_time(up{job="prometheus"}[%ds])) * 0)' % (seconds, seconds)
    series = attempt('昨日告警', prom, history, end - 0.001)
    if series is not None:
        add('昨日告警', '统计' if series else '未知', f'{series[0][1]:.0f} 组告警曾触发（按标签去重）' if series else '无历史采集样本')
    if any('cadvisor' in host for host in hosts):
        expression = 'sum by(hostname,container) (changes(container_start_time_seconds{job="cadvisor",container!=""}[%ds]))' % seconds
        changes = attempt('昨日容器', prom, expression, end - 0.001)
        if changes is not None:
            for host in hosts:
                if 'cadvisor' not in host:
                    continue
                name = host['hostname']
                samples = [(labels.get('container'), value) for labels, value in changes if labels.get('hostname') == name]
                if not samples:
                    add('昨日容器', '未知', f'{name} 无容器启动时间样本')
                for service, value in samples:
                    if value:
                        add('昨日容器', '统计', f'{name} / {service} 启动时间变化 {value:.0f} 次')
            if changes and not any(value for _, value in changes):
                add('昨日容器', '统计', '未观测到容器启动时间变化')
    totals = {}
    for label, selector in LOGS.items():
        data = attempt(label, query, 'LOKI', f'sum(count_over_time({selector}[{seconds}s]))', end * 10**9 - 1)
        totals[label] = None if data is None else (data[0][1] if data else 0)
    for total, errors in [('Nginx 请求', 'Nginx 5xx'), ('Docker 日志', 'ERROR/FATAL 匹配行')]:
        count, failed = totals[total], totals[errors]
        if not count or failed is None:
            add('昨日日志', '未知', total + ' 无样本或查询失败')
        else:
            add('昨日日志', '统计', f'{total} {count:.0f} · {errors} {failed:.0f}（{failed/count:.2%}）')
    backup = attempt('配置备份', backup_status, folder, now)
    if backup:
        add('配置备份', *backup)
    return report
