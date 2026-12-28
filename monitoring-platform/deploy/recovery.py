"""Offline, immutable snapshots of Compose volumes; restore only into new volumes."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HELPER = 'python:3.12-alpine'
VOLUMES = ('prometheus-data', 'grafana-data', 'loki-data', 'alertmanager-data', 'notification-state', 'promtail-positions')
REPORT = re.compile(r'(?:daily|weekly|monthly)-\d{4}-\d{2}-\d{2}\.(?:html|json)')


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True).strip()


def digest(path):
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            checksum.update(chunk)
    return checksum.hexdigest()


def names(project):
    if not re.fullmatch('[a-z0-9][a-z0-9_-]*', project):
        raise ValueError('无效项目名')
    return {key: f'{project}_{key}' for key in VOLUMES}


def transfer(name, path, restore=False):
    mount = f'type=volume,src={name},dst=/data,volume-nocopy' + ('' if restore else ',readonly')
    command = ['docker', 'run', '--rm', '-i', '--network=none', '--read-only', '--mount', mount, HELPER]
    if restore:
        with path.open('rb') as stream:
            subprocess.run(command + ['sh', '-ec', 'test -z "$(ls -A /data)" && tar -xzpf - -C /data'], stdin=stream, check=True)
    else:
        with path.open('xb') as stream:
            subprocess.run(command + ['tar', '-czf', '-', '-C', '/data', '.'], stdout=stream, check=True)


def ensure_stopped(volumes):
    for key, name in volumes.items():
        info = json.loads(docker('volume', 'inspect', name))[0]
        labels = info.get('Labels') or {}
        if labels.get('com.docker.compose.volume') != key or labels.get('com.docker.compose.project') != name[:-(len(key)+1)]:
            raise ValueError('卷不属于指定项目：' + name)
        if docker('ps', '-q', '--filter', 'volume=' + name):
            raise ValueError('仍有容器使用数据卷，请先安排停写：' + name)


def snapshot(project, folder, reports):
    volumes = names(project)
    ensure_stopped(volumes)
    if folder.exists():
        raise ValueError('目标快照目录已存在')
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        staging = Path(temp) / 'snapshot'
        staging.mkdir(mode=0o700)
        for key, name in volumes.items():
            transfer(name, staging / (key + '.tar.gz'))
        with tarfile.open(staging / 'reports.tar.gz', 'x:gz') as archive:
            for report in reports.glob('*'):
                if report.is_file() and not report.is_symlink() and REPORT.fullmatch(report.name):
                    archive.add(report, arcname=report.name)
        ensure_stopped(volumes)
        meta = {'project': project, 'created': int(time.time()), 'sha256': {path.name: digest(path) for path in staging.glob('*.tar.gz')}}
        (staging / 'manifest.json').write_text(json.dumps(meta, indent=2), encoding='utf8')
        verify(staging)
        staging.rename(folder)


def verify(folder):
    meta = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    expected = {key + '.tar.gz' for key in (*VOLUMES, 'reports')}
    if set(meta['sha256']) != expected:
        raise ValueError('快照文件清单不完整')
    for name in sorted(expected):
        path = folder / name
        if path.is_symlink() or digest(path) != meta['sha256'][name]:
            raise ValueError('摘要不匹配：' + name)
        with tarfile.open(path, 'r:gz') as archive:
            seen = set()
            for item in archive:
                if name == 'reports.tar.gz':
                    if not item.isfile() or not REPORT.fullmatch(item.name) or item.name in seen:
                        raise ValueError('报告归档条目无效')
                    seen.add(item.name)
                if not (item.isfile() or item.isdir()) or item.name.startswith('/') or '..' in item.name.split('/'):
                    raise ValueError('包含不支持的归档条目：' + name)
    return meta


def restore(project, folder, reports):
    volumes = names(project)
    verify(folder)
    existing = set(docker('volume', 'ls', '-q').splitlines())
    if existing.intersection(volumes.values()) or reports.exists():
        raise ValueError('恢复目标已存在，拒绝覆盖，请使用新项目名和空白路径')
    for key, name in volumes.items():
        docker('volume', 'create', '--label', 'com.docker.compose.project=' + project,
               '--label', 'com.docker.compose.volume=' + key, name)
        transfer(name, folder / (key + '.tar.gz'), restore=True)
    reports.mkdir(parents=True, mode=0o700)
    with tarfile.open(folder / 'reports.tar.gz', 'r:gz') as archive:
        for item in archive:
            with (reports / item.name).open('xb') as output:
                output.write(archive.extractfile(item).read())


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['snapshot', 'verify', 'restore'])
    parser.add_argument('folder', type=Path)
    parser.add_argument('--project')
    parser.add_argument('--reports', type=Path)
    args = parser.parse_args()
    start = time.monotonic()
    if args.action == 'snapshot':
        snapshot(args.project or 'monitoring', args.folder, args.reports or ROOT / 'reports')
    elif args.action == 'restore':
        if not args.project or not args.reports:
            parser.error('恢复需要显式指定 --project 和 --reports')
        restore(args.project, args.folder, args.reports)
    else:
        print(json.dumps(verify(args.folder), indent=2))
    print(f'{args.action} 完成，耗时 {time.monotonic()-start:.1f}s')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError, KeyError) as error:
        sys.exit(f'灾备操作中止：{error}')
