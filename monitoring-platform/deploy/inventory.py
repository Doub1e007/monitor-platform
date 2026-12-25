import argparse
import json
import os
import re
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / 'prometheus'
LABELS = ('hostname', 'env', 'project', 'team', 'region', 'role')
JOBS = {'node': 'node-exporter', 'cadvisor': 'cadvisor'}


def metric(name, labels):
    pairs = ','.join(f'{key}="{value}"' for key, value in labels.items())
    return f'{name}{{{pairs}}} 1\n'


def render(hosts):
    if not isinstance(hosts, list) or not hosts:
        raise ValueError('主机清单必须是非空数组')
    targets = {key: [] for key in JOBS}
    names, endpoints = set(), set()
    metrics = []
    for host in hosts:
        if not isinstance(host, dict) or set(host) - set(LABELS) - {'node', 'cadvisor', 'services'}:
            raise ValueError(f'主机格式或字段错误: {host}')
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
    files['textfile/inventory.prom'] = ''.join(metrics)
    return files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        files = render(json.loads((ROOT / 'inventory.json').read_text(encoding='utf-8')))
        for relative, content in files.items():
            path = ROOT / relative
            if args.check:
                if not path.exists() or path.read_text(encoding='utf-8') != content:
                    parser.error(f'{relative} 未同步，请运行 python3 deploy/inventory.py')
                continue
            path.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', newline='\n', encoding='utf-8') as output:
                output.write(content)
            os.chmod(output.name, 0o644)
            os.replace(output.name, path)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print('主机清单校验通过' if args.check else '采集目标和预期服务已同步')


if __name__ == '__main__':
    main()
