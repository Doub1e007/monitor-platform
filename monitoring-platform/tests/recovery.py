import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy'))
import recovery


def drill(folder):
    source = 'drill' + uuid.uuid4().hex
    target = source + 'restore'
    names = recovery.names(source)
    restored = recovery.names(target)
    snapshots = folder / 'snapshot'
    try:
        for key, name in names.items():
            recovery.docker('volume', 'create', '--label', 'com.docker.compose.project=' + source,
                            '--label', 'com.docker.compose.volume=' + key, name)
            recovery.docker('run', '--rm', '--network=none', '-v', name + ':/data', recovery.HELPER,
                            'sh', '-c', 'echo "$1" > /data/proof', 'sh', key)
        (folder / 'daily-2026-01-02.json').write_text('{}')
        (folder / 'weekly-2026-01-05.html').write_text('week')
        (folder / 'monthly-2026-01-01.json').write_text('{}')
        (folder / 'daily-other.json').write_text('not a report')
        recovery.snapshot(source, snapshots, folder)
        recovery.restore(target, snapshots, folder / 'recovered')
        for key, name in restored.items():
            assert recovery.docker('run', '--rm', '--network=none', '-v', name + ':/data:ro', recovery.HELPER, 'cat', '/data/proof') == key
        assert (folder / 'recovered/daily-2026-01-02.json').read_text() == '{}'
        assert (folder / 'recovered/weekly-2026-01-05.html').read_text() == 'week'
        assert (folder / 'recovered/monthly-2026-01-01.json').read_text() == '{}'
        assert not (folder / 'recovered/daily-other.json').exists()
        try:
            recovery.restore(target, snapshots, folder / 'second')
            raise AssertionError('existing destination accepted')
        except ValueError:
            pass
        (snapshots / 'grafana-data.tar.gz').write_bytes(b'corrupt')
        try:
            recovery.verify(snapshots)
            raise AssertionError('tampered copy accepted')
        except ValueError:
            pass
        print('PASS: isolated volume restore, reports, overwrite protection, checksum')
    finally:
        existing = set(recovery.docker('volume', 'ls', '-q').splitlines())
        for name in existing.intersection([*names.values(), *restored.values()]):
            subprocess.run(['docker', 'volume', 'rm', name], check=True, stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        drill(Path(temp))
