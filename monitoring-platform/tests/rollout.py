"""Exercise a failed release against a disposable Compose project without host mounts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy'))
from rollout import checkpoint, compose, rollout


def drill(root):
    name = 'rollback' + uuid.uuid4().hex[:10]
    previous, candidate, log = [root / folder for folder in ('old', 'new', 'log')]
    log.mkdir()
    for folder in (previous, candidate):
        (folder / 'deploy').mkdir(parents=True)
        config = {'name': name, 'services': {'probe': {
            'image': 'python:3.12-alpine', 'network_mode': 'none', 'read_only': True,
            'environment': {'RELEASE': folder.name}, 'command': ['sleep', '240']}}}
        (folder / 'docker-compose.yml').write_text(json.dumps(config), encoding='utf8')
    (candidate / 'deploy/deploy.sh').write_text('''set -eu
docker compose up -d --no-build --pull never
test "$(docker compose exec -T probe printenv RELEASE)" = new
echo switched > switched
exit 1
''', encoding='utf8', newline='\n')
    (previous / 'deploy/readiness.py').write_text('import sys; sys.exit(0)')
    (previous / 'deploy/health_check.sh').write_text('test "$(docker compose exec -T probe printenv RELEASE)" = old')
    try:
        compose(previous, 'up', '-d', '--pull', 'never')
        base = json.loads(compose(previous, 'config', '--format', 'json'))
        pins = checkpoint(previous, base)
        assert rollout(previous, candidate, log, pins) == 1
        assert (candidate / 'switched').is_file()
        assert checkpoint(previous, base) == pins
        assert compose(previous, 'exec', '-T', 'probe', 'printenv', 'RELEASE') == 'old'
        print('PASS: changed release, failed acceptance, restored previous image and configuration')
    finally:
        subprocess.run(['docker', 'compose', '-p', name, 'down'], cwd=previous, check=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        drill(Path(directory).resolve())
