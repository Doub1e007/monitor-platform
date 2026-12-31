"""Exercise a simulated fault and its resolution through an isolated alert pipeline."""
import json
import os
from pathlib import Path
import subprocess
import time
import uuid


LAB = Path(__file__).resolve().parents[1] / 'trading/lab'
QUERY = '''
import json, sqlite3
with sqlite3.connect('file:notifications.db?mode=ro', uri=True) as database:
    print(json.dumps([json.loads(row[0]) for row in database.execute('SELECT event FROM incidents')]))
'''


def exercise():
    project = 'sim' + uuid.uuid4().hex[:12]

    def compose(*args, scenario='position_break'):
        return subprocess.check_output(['docker', 'compose', '-f', 'compose.yml', '-p', project, *args],
                                       cwd=LAB, env=dict(os.environ, SIM_SCENARIO=scenario), text=True)

    def wait(status):
        end = time.monotonic() + 100
        while time.monotonic() < end:
            try:
                rows = json.loads(compose('exec', '-T', 'webhook-receiver', 'python3', '-c', QUERY))
            except subprocess.CalledProcessError:
                time.sleep(2)
                continue
            for row in rows:
                assert row['demo'] is True and row['labels']['env'] == 'simulation'
                if (row['labels'].get('check') == 'position' and row['labels'].get('result') == 'p0'
                        and row['status'] == status):
                    return row['id']
            time.sleep(2)
        raise AssertionError('No simulated position incident in state ' + status)

    try:
        compose('up', '-d')
        event = wait('firing')
        compose('up', '-d', '--no-deps', 'replay', scenario='healthy')
        assert wait('resolved') == event
        print('PASS simulated position discrepancy fired and resolved in isolated demo gateway')
    finally:
        compose('down', '-v')


if __name__ == '__main__':
    exercise()
