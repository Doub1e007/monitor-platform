import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from duty import schedule
from notify import Gateway, events
import ops


class DeskTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'notifications.db'
        gateway = Gateway(None, path)
        self.addCleanup(gateway.db.close)
        self.db = gateway.db
        self.db.row_factory = sqlite3.Row
        self.operator = {'name':'值班员', 'role':'Editor'}
        self.viewer = {'name':'观察员', 'role':'Viewer'}
        self.admin = {'name':'管理员', 'role':'Admin'}
        state = patch.object(ops, 'DATABASE', path)
        state.start()
        self.addCleanup(state.stop)
        event = next(events({'alerts':[dict(status='firing', labels=dict(alertname='HostDown',hostname='server-01'))]}))
        self.key = event['id']
        with patch('builtins.print'):
            gateway.notify(event)

    def test_roles_and_duplicate_ack(self):
        with self.assertRaises(ops.Problem) as denied:
            ops.update(self.db, self.key, self.viewer, {'action':'ack'})
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(ops.update(self.db, self.key, self.operator, {'action':'ack'})['owner'], '值班员')
        with self.assertRaises(ops.Problem) as taken:
            ops.update(self.db, self.key, self.admin, {'action':'ack'})
        self.assertEqual(taken.exception.status, 409)
        with self.assertRaises(ops.Problem):
            ops.update(self.db, self.key, self.operator, {'action':'silence','minutes':15,'message':'维护'})
        self.assertEqual(ops.overview(self.db, {'q':['值班员']})['counts']['assigned'], 1)
        with self.assertRaises(ops.Problem):
            ops.api(self.db, self.viewer, '/api/audit', {}, None)

    def test_permissions_fail_closed(self):
        with self.assertRaises(ops.Problem):
            ops.identity(None)
        with patch('ops.upstream', side_effect=[{'login':'test'}, [{'orgId':2,'role':'Admin'}]]), self.assertRaises(ops.Problem):
            ops.identity('Basic dGVzdA==')
        with self.assertRaises(ops.Problem):
            ops.update(self.db, self.key, self.admin, {'action':'run','message':'invalid'})

    def test_trading_replay_is_read_only_and_isolated(self):
        before = self.db.total_changes
        self.assertEqual(ops.api(self.db, self.viewer, '/api/trading', {'scenario':['stalled']}, None)['status'], 'p1')
        with self.assertRaises(ops.Problem) as invalid:
            ops.api(self.db, self.admin, '/api/trading', {'scenario':['not-a-scenario']}, None)
        self.assertEqual(invalid.exception.status, 400)
        with self.assertRaises(ops.Problem) as denied:
            ops.api(self.db, self.admin, '/api/trading', {}, {'scenario':'stalled'})
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(before, self.db.total_changes)

    def test_roster(self):
        shift = dict(name='白班', team='ops', route='day', start='2026-01-01T09:00:00+08:00',end='2026-01-01T17:00:00+08:00')
        with self.assertRaises(ValueError):
            schedule(json.dumps([shift,shift]))
        with self.assertRaises(ValueError):
            schedule(json.dumps([shift]), {'other':{}})
        routes = {key:{'url':'http://localhost/'+key} for key in ('default','escalation','day')}
        gateway = Gateway(routes, ':memory:',json.dumps([shift]))
        self.addCleanup(gateway.db.close)
        event = dict(status='firing', id='incident', labels={'team':'ops'}, text='notice')
        with patch('notify.send',return_value=True) as send:
            with patch('notify.time.time',return_value=gateway.shifts[0]['start']):
                gateway.notify(event)
            with patch('notify.time.time',return_value=gateway.shifts[0]['end']):
                gateway.notify(dict(event,status='resolved'))
            self.assertEqual([call.args[0]['url'] for call in send.call_args_list],
                             ['http://localhost/day','http://localhost/day','http://localhost/default'])

    def test_retry_and_retention(self):
        self.db.execute("INSERT INTO outbox VALUES (?,'default','primary',?,3)", (self.key, time.time()+300))
        result = ops.update(self.db, self.key, self.admin, {'action':'retry','message':'渠道已修复'})
        self.assertEqual(result['pending'][0]['retry'], 0)
        self.assertEqual(result['timeline'][0]['action'], 'retry')

    def test_report_scope(self):
        for name in ['unrelated.json', '../inventory.json','daily-2026-12-21.html']:
            with self.assertRaises(ops.Problem):
                ops.api(self.db, self.viewer, '/api/reports/'+name, {}, None)
