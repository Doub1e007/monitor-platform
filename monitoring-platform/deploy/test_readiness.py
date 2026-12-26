import unittest
from unittest.mock import patch

import readiness


class ReadinessTest(unittest.TestCase):
    @patch.dict('os.environ', STRICT_MODE='1')
    @patch('readiness.Path.read_text', return_value='[{"targets":["http://demo/"]}]')
    def test_missing_targets(self, read):
        inventory = ('inventory', 'node-exporter:9100')
        business = ('business-http', 'http://demo/')
        targets = {('prometheus', 'localhost:9090'): 1, inventory: 1, business: 1, ('node-exporter', 'demo:9100'): 1}
        targets.update({('platform', name): 1 for name in ['alertmanager:9093', 'loki:3100', 'grafana:3000', 'promtail:9080', 'webhook-receiver:5001']})
        hosts = [{'node': 'demo:9100'}]
        recent = {('platform', 'webhook-receiver:5001'): 20}
        with patch('readiness.query', side_effect=[targets, {business: 1}, {inventory: 1}, recent, recent]):
            self.assertEqual(readiness.failures(hosts), [])
        targets[('node-exporter', 'demo:9100')] = 0
        with patch('readiness.query', side_effect=[targets, {}, {}, recent, {}]):
            self.assertEqual(readiness.failures(hosts), ['node-exporter/demo:9100', '探测采集失败：http://demo/', '清单指标缺失', '日志心跳缺失：docker'])
