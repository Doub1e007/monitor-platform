import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import remediate


class RemediationTest(unittest.TestCase):
    @patch('remediate.subprocess.run')
    @patch('remediate.firing',return_value=['InspectionFailed'])
    def test_guard(self, firing, run):
        self.assertEqual(remediate.run('inspection',False,''),0)
        with self.assertRaises(ValueError):
            remediate.run('inspection',True,'')
        firing.return_value = []
        self.assertEqual(remediate.run('inspection',True,'test'),0)
        run.assert_not_called()

    @patch('remediate.time.sleep')
    @patch('remediate.firing', side_effect=[['InspectionMissing'],[],['InspectionMissing']])
    @patch('remediate.subprocess.run')
    def test_execute_once_and_verify(self, run, firing, sleep):
        run.return_value.returncode=0
        with tempfile.TemporaryDirectory() as directory, patch.object(remediate,'ROOT',Path(directory)):
            self.assertEqual(remediate.run('inspection',True,'manual retry'),0)
            with self.assertRaises(ValueError):
                remediate.run('inspection',True,'manual retry')
            run.assert_called_once_with(['bash','deploy/monitor.sh','inspect'], cwd=Path(directory))
            log = next(Path(directory).rglob('*.jsonl'))
            self.assertEqual([json.loads(line)['status'] for line in log.read_text(encoding='utf8').splitlines()],['started','verified'])
