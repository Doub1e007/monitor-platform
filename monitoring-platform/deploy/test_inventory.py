from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import inventory


class ChangeTest(unittest.TestCase):
    def test_service_dependency_scope(self):
        current = inventory.snapshot()
        self.assertEqual(inventory.topology(current['hosts'],current['business'])[0]['hosts'],['monitor-01'])
        current['business'][0]['labels']['project']='elsewhere'
        with self.assertRaises(ValueError):
            inventory.topology(current['hosts'],current['business'])

    def test_preview_apply_conflict_rollback(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            root = Path(temp) / 'prometheus'
            shutil.copytree(inventory.ROOT, root)
            with patch.object(inventory, 'ROOT', root):
                before = inventory.snapshot()
                plan = dict(inventory.snapshot(), reason='owner change', base=inventory.revision(before))
                plan['hosts'][0]['team'] = 'team-2'
                inventory.change(plan,False)
                self.assertEqual(before, inventory.snapshot())
                inventory.change(plan,True)
                self.assertIn('team-2',(root / 'textfile/inventory.prom').read_text(encoding='utf8'))
                with self.assertRaises(ValueError):
                    inventory.change(plan,True)
                rollback = next(Path(temp).rglob('rollback.json'))
                inventory.change(json.loads(rollback.read_text(encoding='utf8')),True)
                self.assertEqual(before,inventory.snapshot())

    def test_reject_invalid_business(self):
        before = inventory.snapshot()
        plan = dict(before, reason='test', base=inventory.revision(before), business=before['business']*2)
        with self.assertRaises(ValueError):
            inventory.validate_change(plan, before)
