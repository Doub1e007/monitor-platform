import argparse
import difflib
import getpass
import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1] / 'prometheus'
LABELS = ('hostname', 'env', 'project', 'team', 'region', 'role')
JOBS = {'node': 'node-exporter', 'cadvisor': 'cadvisor'}
ENGINES = {'redis','mysql','postgres','nginx','jvm','rabbitmq','kafka'}


def metric(name, labels):
    pairs = ','.join(f'{key}={json.dumps(value, ensure_ascii=False)}' for key, value in labels.items())
    return f'{name}{{{pairs}}} 1\n'


def business_metrics(groups):
    expected = {}
    if not isinstance(groups, list) or not groups:
        raise ValueError('业务清单不能为空')
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get('targets'), list) or not group['targets']:
            raise ValueError('业务目标组缺少 targets')
        labels = group.get('labels', {})
        required = ('service', 'env', 'team', 'project')
        if not isinstance(labels, dict) or any(not isinstance(labels.get(key), str) or not labels[key].strip() for key in required):
            raise ValueError('业务目标必须包含 service/env/team/project')
        if any(not re.fullmatch('[A-Za-z][A-Za-z0-9_]*', key) or key in ('instance', 'job', 'address') or not isinstance(value, str)
               for key, value in labels.items()):
            raise ValueError('无效业务标签')
        for url in group['targets']:
            if not isinstance(url, str) or any(char.isspace() for char in url):
                raise ValueError('无效业务地址')
            parsed = urlsplit(url)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None or url in expected:
                raise ValueError('业务地址重复、含认证信息或不是 HTTP(S) 地址')
            expected[url] = metric('inventory_business_expected', dict(address=url, **{key: labels[key] for key in required}))
    return ''.join(expected.values())


def middleware():
    groups = []
    seen = set()
    for path in sorted((ROOT / 'targets/middleware').glob('*.json')):
        items = json.loads(path.read_text(encoding='utf8'))
        if not isinstance(items, list):
            raise ValueError('中间件文件必须是数组：' + path.name)
        for item in items:
            labels = item.get('labels') if isinstance(item, dict) else None
            required = {'engine','service','env','team','project'}
            if (not isinstance(labels,dict) or not required <= labels.keys() or set(labels)-required-{'metrics_path','depends_on'}
                    or not all(isinstance(value,str) and value.strip() for value in labels.values())
                    or labels['engine'] not in ENGINES or not re.fullmatch('/[a-zA-Z0-9_./-]+', labels.get('metrics_path','/metrics'))):
                raise ValueError('中间件标签或指标路径无效：' + path.name)
            if not isinstance(item.get('targets'),list) or not item['targets']:
                raise ValueError('中间件组缺少采集目标')
            for endpoint in item['targets']:
                if (not isinstance(endpoint,str) or not re.fullmatch(r'[a-zA-Z0-9_.-]+:\d{1,5}',endpoint)
                        or not 1 <= int(endpoint.split(':')[1]) <= 65535 or endpoint in seen):
                    raise ValueError('中间件采集地址无效或重复')
                seen.add(endpoint)
            groups.append(item)
    return groups


def topology(hosts, groups):
    locations = {}
    graph = {}
    for host in hosts:
        for name in host.get('services',[]):
            key = (host['env'],host['project'],name)
            locations.setdefault(key,[]).append(host['hostname'])
    for group in groups:
        labels = group['labels']
        key = (labels['env'],labels['project'],labels['service'])
        dependencies = [name.strip() for name in labels.get('depends_on','').split(',') if name.strip()]
        graph.setdefault(key,set()).update(dependencies)
    edges = []
    for (env,project,source), dependencies in sorted(graph.items()):
        for target in sorted(dependencies):
            key = (env,project,target)
            if source == target or (key not in graph and key not in locations):
                raise ValueError(f'{env}/{project}/{source} 的依赖不存在或指向自身：{target}')
            edges.append(dict(env=env,project=project,source=source,target=target,hosts=sorted(locations.get(key,[]))))
    return edges


def render(hosts, groups=None):
    if not isinstance(hosts, list) or not hosts:
        raise ValueError('主机清单必须是非空数组')
    targets = {key: [] for key in JOBS}
    names, endpoints = set(), set()
    metrics = []
    for host in hosts:
        if not isinstance(host, dict) or set(host) - set(LABELS) - {'node', 'cadvisor', 'services', 'logs'}:
            raise ValueError(f'主机格式或字段错误: {host}')
        if not isinstance(host.get('logs', False), bool):
            raise ValueError('logs 必须为布尔值')
        labels = {key: host.get(key) for key in LABELS}
        services = host.get('services', [])
        if not isinstance(services, list) or (services and not host.get('cadvisor')):
            raise ValueError('services 必须为数组，监控服务需要 cadvisor')
        for value in [*labels.values(), *services]:
            if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', value):
                raise ValueError(f'标签或服务名缺失或不合法: {value}')
        if labels['hostname'] in names or len(set(services)) != len(services):
            raise ValueError(f'主机名或服务重复: {labels["hostname"]}')
        names.add(labels['hostname'])
        if host.get('logs'):
            metrics.append(metric('inventory_log_expected', labels))
        for key, job in JOBS.items():
            if key == 'cadvisor' and key not in host:
                continue
            address = host.get(key)
            if not isinstance(address, str) or not re.fullmatch(r'[\w.-]+:[0-9]{1,5}', address, re.ASCII) or not 1 <= int(address.split(':')[1]) <= 65535:
                raise ValueError(f'{key} 地址必须是主机名或 IPv4:端口: {address}')
            if address in endpoints:
                raise ValueError(f'重复采集地址: {address}')
            endpoints.add(address)
            targets[key].append({'targets': [address], 'labels': labels})
            metrics.append(metric('inventory_target_expected', dict(labels, target_job=job, address=address)))
        for service in services:
            metrics.append(metric('inventory_service_expected', dict(labels, container=service)))
    files = {f'targets/{key}/managed.json': json.dumps(items, indent=2) + '\n' for key, items in targets.items()}
    if groups is None:
        groups = json.loads((ROOT / 'targets/business.json').read_text(encoding='utf8'))
    metrics.append(business_metrics(groups))
    additional = middleware()
    topology(hosts, groups + additional)
    for group in additional:
        for endpoint in group['targets']:
            labels = {key:group['labels'][key] for key in ('engine','service','env','team','project')}
            metrics.append(metric('inventory_middleware_expected',dict(labels,address=endpoint)))
    files['textfile/inventory.prom'] = ''.join(metrics)
    return files


def snapshot():
    return {'hosts': json.loads((ROOT / 'inventory.json').read_text(encoding='utf8')),
            'business': json.loads((ROOT / 'targets/business.json').read_text(encoding='utf8'))}


def revision(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def validate_change(plan, current):
    if not isinstance(plan, dict) or plan.get('base') != revision(current):
        raise ValueError('变更基线已过期，请重新下载清单')
    if not isinstance(plan.get('reason'), str) or not 1 <= len(plan['reason'].strip()) <= 240:
        raise ValueError('请填写变更原因（1–240 字）')
    proposed = {key: plan.get(key) for key in ('hosts', 'business')}
    if not isinstance(proposed['business'], list):
        raise ValueError('业务清单格式错误')
    render(proposed['hosts'], proposed['business'])
    if proposed == current:
        raise ValueError('清单没有变化')
    return proposed


def write(path, content):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', newline='\n', encoding='utf-8') as output:
        output.write(content)
    os.chmod(output.name, 0o644)
    os.replace(output.name, path)


def change(plan, apply):
    current = snapshot()
    proposed = validate_change(plan, current)

    def pretty(data):
        return json.dumps(data, indent=2, ensure_ascii=False) + '\n'

    print('变更原因：', plan['reason'])
    print(''.join(difflib.unified_diff(pretty(current).splitlines(True), pretty(proposed).splitlines(True), 'current', 'candidate')))
    if not apply:
        print('仅预览，未更改采集目标')
        return
    history = ROOT.parent / '.releases' / 'inventory' / uuid.uuid4().hex
    history.mkdir(parents=True, mode=0o700)
    rollback = dict(current, base=revision(proposed), reason='撤回 ' + history.name)
    (history / 'rollback.json').write_text(pretty(rollback), encoding='utf8')
    (history / 'change.json').write_text(pretty(dict(plan, applied_by=getpass.getuser())), encoding='utf8')
    files = {'inventory.json': pretty(proposed['hosts']), 'targets/business.json': pretty(proposed['business']),
             **render(proposed['hosts'], proposed['business'])}
    original = {name: (ROOT / name).read_text(encoding='utf8') for name in files}
    if snapshot() != current:
        raise ValueError('清单已被其他人更新')
    written = []
    try:
        for name, content in files.items():
            write(ROOT / name, content)
            written.append(name)
    except (OSError, KeyboardInterrupt):
        for name in reversed(written):
            write(ROOT / name, original[name])
        raise
    print('采集清单已更新，回退文件：', history / 'rollback.json')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--change', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        if args.apply and not args.change or args.check and args.change:
            parser.error('请使用 --check 或 --change FILE [--apply]')
        if args.change:
            return change(json.loads(args.change.read_text(encoding='utf8')), args.apply)
        files = render(json.loads((ROOT / 'inventory.json').read_text(encoding='utf-8')))
        for relative, content in files.items():
            path = ROOT / relative
            if args.check:
                if not path.exists() or path.read_text(encoding='utf-8') != content:
                    parser.error(f'{relative} 未同步，请运行 python3 deploy/inventory.py')
                continue
            write(path, content)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print('主机清单校验通过' if args.check else '采集目标和预期服务已同步')


if __name__ == '__main__':
    main()
