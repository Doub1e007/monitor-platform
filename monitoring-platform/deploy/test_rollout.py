import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import rollout


class RolloutTest(unittest.TestCase):
    def test_incompatible(self):
        services = {key: {'image': key + ':1'} for key in rollout.STATEFUL}
        base = {'services': services, 'name': 'test'}
        rollover = dict(base, services=dict(services, loki={'image': 'loki:2'}))
        with self.assertRaises(ValueError):
            rollout.check_compatible(base, rollover)

    @patch('rollout.compose')
    @patch('rollout.subprocess.run')
    def test_failed_rollout(self, run, compose):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder)
            run.return_value.returncode = 1
            self.assertEqual(rollout.rollout(log, log / 'candidate', log, {}), 1)
            self.assertEqual(run.call_count, 3)
            self.assertIn('never', compose.call_args.args)
            self.assertEqual(json.loads((log / 'events.jsonl').read_text(encoding='utf8').splitlines()[-1])['status'], 'rolled_back')
            compose.side_effect = subprocess.CalledProcessError(1, 'compose')
            self.assertEqual(rollout.rollout(log, log / 'candidate', log, {}), 2)
