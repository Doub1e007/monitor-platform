"""Roll out an immutable sibling release, keeping the previous release intact."""
import argparse
import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
STATEFUL = ('prometheus', 'grafana', 'loki', 'alertmanager', 'webhook-receiver', 'alloy', 'ops-console')


def environment():
    env = os.environ.copy()
    for key in ('PROJECT_ROOT', 'SCRIPT_DIR', 'LOG_DIR', 'LOCK_DIR', 'COMPOSE_FILE', 'COMPOSE_ENV_FILES', 'ROLLOUT_PINNED', 'SKIP_ENV_CHECK'):
        env.pop(key, None)
    env['STRICT_MODE'] = '1'
    return env


def compose(folder, *args):
    return subprocess.check_output(['docker', 'compose', *args], cwd=folder, env=environment(), text=True).strip()


def check_compatible(current, candidate):
    def mounts(service):
        return sorted((item.get('source',''), item['target']) for item in service.get('volumes', []) if item['type'] == 'volume')

    if current['name'] != candidate['name'] or current.get('volumes') != candidate.get('volumes'):
        raise ValueError('项目名或持久卷已变化，禁止自动回滚')
    if set(current['services']) != set(candidate['services']):
        raise ValueError('服务清单变化，请走人工迁移')
    for name, before in current['services'].items():
        after = candidate['services'][name]
        if before.get('environment', {}).get('DEPLOY_ENV') == 'production' and after.get('environment', {}).get('DEPLOY_ENV') != 'production':
            raise ValueError('禁止将生产环境降级为演示环境')
        if mounts(before) != mounts(after):
            raise ValueError(f'{name} 的存储挂载发生变化，请走人工迁移')
        if name in STATEFUL and before['image'] != after['image']:
            raise ValueError(f'{name} 的存储兼容性不确定，请先执行灾备演练并人工升级')


def checkpoint(folder, config):
    pins = {}
    for name, settings in config['services'].items():
        container = compose(folder, 'ps', '-q', name)
        if not container or '\n' in container:
            raise ValueError('未找到唯一运行实例：' + name)
        info = json.loads(subprocess.check_output(['docker', 'inspect', container], text=True))[0]
        labels = info['Config']['Labels']
        if (Path(labels['com.docker.compose.project.working_dir']).resolve() != folder
                or labels['com.docker.compose.project'] != config['name'] or labels['com.docker.compose.service'] != name):
            raise ValueError('运行实例不属于当前版本目录')
        image = info['Image']
        if not image.startswith('sha256:') or not settings.get('image'):
            raise ValueError('无法锁定镜像：' + name)
        pins[name] = {'image': image}
    return pins


def rollout(previous, candidate, log, pins, next_pins=None, mode='demo'):
    def record(status):
        with (log / 'events.jsonl').open('a', encoding='utf8') as output:
            print(json.dumps(dict(at=int(time.time()), actor=getpass.getuser(), previous=str(previous),
                                  candidate=str(candidate), status=status), ensure_ascii=False), file=output)
        print(status, flush=True)

    override = log / 'rollback.json'
    override.write_text(json.dumps({'services': pins}, indent=2), encoding='utf8')
    forward = log / 'candidate.json'
    forward.write_text(json.dumps({'services': next_pins if next_pins is not None else pins}), encoding='utf8')
    env = environment()
    env.update(ROLLOUT_PINNED='1', COMPOSE_FILE=os.pathsep.join(['docker-compose.yml', str(forward)]))
    shell = os.getenv('BASH_BIN', 'bash')
    record('deploying')
    try:
        result = subprocess.run([shell, 'deploy/deploy.sh'], cwd=candidate, env=env)
        if result.returncode == 0:
            record('accepted')
            return 0
    except (OSError, subprocess.SubprocessError, KeyboardInterrupt):
        record('interrupted')
    record('rolling_back')
    try:
        compose(previous, '-f', 'docker-compose.yml', '-f', str(override), 'up', '-d', '--force-recreate', '--pull', 'never', '--no-build')
        previous_env = dict(environment(), DEPLOY_ENV=mode)
        subprocess.run([sys.executable, '-B', 'deploy/readiness.py'], cwd=previous, env=previous_env, check=True)
        subprocess.run([shell, 'deploy/health_check.sh', '--all'], cwd=previous, env=previous_env, check=True)
    except (OSError, subprocess.CalledProcessError):
        record('rollback_failed')
        return 2
    record('rolled_back')
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--apply', action='store_true', help='启动新版本；不加该标志只验证')
    args = parser.parse_args()
    candidate = args.candidate.resolve()
    if ROOT == candidate or ROOT in candidate.parents or candidate in ROOT.parents:
        raise ValueError('候选版本必须位于独立目录')
    for folder in (ROOT, candidate):
        if not (folder / '.env').is_file() or not (folder / 'deploy/deploy.sh').is_file():
            raise ValueError('两个版本都需准备 .env 与部署脚本')
    current, proposed = [json.loads(compose(folder, 'config', '--format', 'json')) for folder in (ROOT, candidate)]
    check_compatible(current, proposed)
    subprocess.run([sys.executable, '-B', 'deploy/inventory.py', '--check'], cwd=candidate, check=True)
    subprocess.run([sys.executable, '-B', 'deploy/preflight.py', '--state-dir', str(ROOT / 'prometheus/textfile')],
                   cwd=candidate, input=json.dumps(proposed).encode(), check=True)
    subprocess.run([os.getenv('BASH_BIN', 'bash'), 'deploy/health_check.sh', '--all'], cwd=ROOT, env=environment(), check=True)
    pins = checkpoint(ROOT, current)
    if not args.apply:
        print('版本可回滚检查通过；未启动候选版本')
        return 0
    log = ROOT / '.releases' / uuid.uuid4().hex
    log.mkdir(mode=0o700, parents=True)
    for directory in ('reports', 'backups'):
        source = ROOT / directory
        target = candidate / directory
        if source.is_dir() and source.resolve() != target.resolve():
            if target.exists() or target.is_symlink():
                raise ValueError('候选版本需使用空白目录或共用运行目录：' + directory)
            shutil.copytree(source, target, symlinks=True)
    for filename in ('backup.prom', 'inspection.prom'):
        state = ROOT / 'prometheus/textfile' / filename
        dest = candidate / 'prometheus/textfile' / filename
        if state.is_file():
            if dest.exists() or dest.is_symlink():
                raise ValueError('候选版本必须是无运行状态的新目录：' + filename)
            shutil.copy2(state, dest)
    next_pins = dict(pins)
    for service, settings in proposed['services'].items():
        if settings['image'] != current['services'][service]['image']:
            compose(candidate, 'pull', service)
            image = subprocess.check_output(['docker', 'image', 'inspect', '--format', '{{.Id}}', settings['image']], text=True).strip()
            next_pins[service] = {'image': image}
    mode = current['services']['webhook-receiver']['environment']['DEPLOY_ENV']
    return rollout(ROOT, candidate, log, pins, next_pins, mode)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f'发布中止：{error}')
