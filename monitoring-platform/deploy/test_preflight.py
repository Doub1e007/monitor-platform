import json
import time
import unittest
from preflight import validate


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.env = dict(DEPLOY_ENV='production', NOTIFY_MODE='production', REMOTE_BACKUP_POLICY='required',
                        DASHBOARD_URL='https://dash.internal/', RUNBOOK_URL='https://docs.internal/',
                        NOTIFY_ROUTES=json.dumps({'default': {'url': 'https://primary.internal/'},
                                                  'escalation': {'url': 'https://secondary.internal/'}}))
        self.grafana = {'GF_SECURITY_ADMIN_PASSWORD': 'non-default-test-value'}
        self.config = {'services': {'webhook-receiver': {'environment': self.env},
                                    'grafana': {'environment': self.grafana}}}
        self.state = dict(monitoring_backup_remote_enabled=1, monitoring_backup_remote_success=1,
                          monitoring_backup_remote_last_success_seconds=time.time())
        self.targets = [{'targets': ['https://shop.internal/']}]

    def check(self):
        return validate(self.config, self.targets, self.state, 30 * 1024**3)

    def test_production(self):
        self.assertEqual(self.check(), 'production')
        self.state.clear()
        with self.assertRaisesRegex(ValueError, '异地备份'):
            self.check()

    def test_block_unsafe_defaults(self):
        self.env.update(NOTIFY_MODE='demo', NOTIFY_ROUTES='{}')
        self.grafana['GF_SECURITY_ADMIN_PASSWORD'] = 'admin123'
        self.targets[0]['targets'] = ['http://nginx/']
        self.config['services']['grafana']['ports'] = [{'host_ip': '0.0.0.0'}]
        with self.assertRaisesRegex(ValueError, 'Grafana.*演示.*主备.*入口.*端口'):
            self.check()

    def test_demo_and_typo(self):
        self.env.update(DEPLOY_ENV='demo', NOTIFY_ROUTES='')
        self.assertEqual(self.check(), 'demo')
        self.env['DEPLOY_ENV'] = 'prodution'
        with self.assertRaises(ValueError):
            self.check()

    def test_production_defaults_and_placeholders(self):
        self.env.pop('REMOTE_BACKUP_POLICY')
        self.state.clear()
        self.grafana['GF_SECURITY_ADMIN_PASSWORD']='1234567890123456'
        self.targets[0]['targets']=['https://127.0.0.2/health']
        with self.assertRaisesRegex(ValueError,'Grafana.*入口.*异地备份'):
            self.check()
