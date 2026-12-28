from datetime import datetime
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import collect
import main


NOW = datetime(2026, 1, 1, 9, 0)
HOSTS = [dict(hostname=name, env='prod', team='ops', project='mall', node=name + ':9100',
              cadvisor=name + ':8080', services=['nginx']) for name in ['web-01', 'web-02']]


def sample_query(source, expression, timestamp):
    if 'inventory_business_expected' in expression:
        return [({'address': 'http://nginx/'}, 1)]
    if 'probe_success' in expression and '[' in expression:
        return [({'instance': 'http://nginx/'}, [(index*15, '1') for index in range(5760)])]
    if 'probe_success' in expression:
        return [({'instance': 'http://nginx/'}, 1)]
    if 'log_canary' in expression:
        return [({'source': source_name}, 30) for source_name in ('docker', 'nginx')]
    if 'monitoring_backup' in expression:
        return [({'__name__': 'monitoring_backup_remote_enabled'}, 0)]
    if 'notification_demo' in expression:
        return [({}, 0)]
    if source == 'LOKI':
        return [] if 'status' in expression or 'FATAL' in expression else [({}, 120)]
    if expression == collect.QUERIES['up']:
        samples = [({'job': job, 'hostname': host['hostname'], 'instance': host[key]}, 1)
                   for host in HOSTS for job, key in [('node-exporter', 'node'), ('cadvisor', 'cadvisor')]]
        samples.extend(({'job': 'platform', 'instance': endpoint}, 1) for endpoint in
                       ['alertmanager:9093', 'grafana:3000', 'loki:3100', 'alloy:9080', 'webhook-receiver:5001'])
        return samples + [({'job': 'inventory', 'instance': 'node-exporter:9100'}, 1),
                          ({'job': 'prometheus', 'instance': 'localhost:9090'}, 1)]
    if expression == collect.QUERIES['heartbeat']:
        return [({}, 32)]
    if expression == collect.QUERIES['containers']:
        return [({'hostname': 'web-01', 'container': 'cadvisor'}, 1), ({'hostname': 'web-02', 'container': 'nginx'}, 1)]
    if 'ALERTS' in expression:
        return [({}, 3)]
    if 'changes(' in expression:
        return [({'hostname': host['hostname'], 'container': 'nginx'}, 0) for host in HOSTS]
    return [({'hostname': 'web-01', 'mountpoint': '/data' if 'filesystem' in expression else ''},
             95 if 'filesystem' in expression else 31), ({'hostname': 'web-02'}, 47)]


class InspectionTest(unittest.TestCase):
    def test_metrics_separate_execution_from_findings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'inspection.prom'
            with patch('main.main', return_value=1):
                self.assertEqual(main.monitored_main(path), 1)
            first = dict(line.split() for line in path.read_text().splitlines())
            self.assertEqual(first['inspection_execution_success'], '1')
            self.assertEqual(first['inspection_exit_code'], '1')
            with patch('main.main', side_effect=TimeoutError()), self.assertRaises(TimeoutError):
                main.monitored_main(path)
            second = dict(line.split() for line in path.read_text().splitlines())
            self.assertEqual(second['inspection_execution_success'], '0')
            self.assertEqual(second['inspection_running'], '0')
            self.assertEqual(first['inspection_last_success_timestamp_seconds'], second['inspection_last_success_timestamp_seconds'])

    @patch('collect.request', return_value=[{'labels': {'alertname': 'BusinessUnavailable'}}])
    def test_operations(self, request):
        def failure(source, expression, timestamp):
            if 'monitoring_backup' in expression:
                return [({'__name__': 'monitoring_backup_remote_' + key}, value)
                        for key, value in [('enabled', 1), ('success', 0), ('last_success_seconds', NOW.timestamp() - 60)]]
            if 'log_canary' in expression:
                return [({'source': 'nginx'}, 10), ({'source': 'docker'}, 210)]
            if 'probe_success' in expression:
                samples = [(index*15, int(index >= 3)) for index in range(200)]
                return [({'instance': 'http://nginx/'}, samples if '[' in expression else 0)]
            return sample_query(source, expression, timestamp)

        with tempfile.TemporaryDirectory() as folder, patch('collect.query', side_effect=failure):
            report = collect.collect(NOW, HOSTS, Path(folder))
        text = main.summarize(report)
        self.assertIn('98.50%', text)
        issues = [row['section'] for row in report['rows'] if row['status'] == '异常']
        for section in ('日志链路', '业务探测', '异地备份', '告警明细'):
            self.assertEqual(issues.count(section), 1)
        self.assertNotIn('当前告警', issues)

    def test_missing_time_not_counted_as_available(self):
        result = collect.availability([(index*15, '1') for index in range(4320)], 86400)
        self.assertEqual(result['coverage'], .75)
        self.assertEqual(result['unknown_seconds'], 21600)
        self.assertEqual(result['availability'], 1)
        self.assertIsNone(collect.availability([], 86400)['availability'])
        self.assertEqual(collect.availability([(15, 0), (30, 0), (120, 0)], 86400)['longest_failure_seconds'], 30)
        collision = collect.availability([(15, 0), (15, 1), (30, 1)], 45)
        self.assertEqual(collision['unknown_seconds'], 15)
        self.assertEqual(collision['availability'], .5)

    def test_previous_calendar_day(self):
        day, end, duration = collect.yesterday(NOW)
        self.assertEqual(day, '2025-12-31')
        self.assertEqual(datetime.fromtimestamp(end), datetime(2026, 1, 1))
        self.assertEqual(datetime.fromtimestamp(end - duration), datetime(2025, 12, 31))

    @patch('collect.query', side_effect=sample_query)
    @patch('collect.request', return_value=[{'labels': {'alertname': 'Watchdog'}}, {'labels': {'alertname': '<test>'}}])
    def test_fleet(self, request, query):
        with tempfile.TemporaryDirectory() as folder:
            report = collect.collect(NOW, HOSTS, Path(folder))
        main.summarize(report)
        self.assertEqual(report['summary']['未知项'], 0)
        self.assertEqual([row['预期服务在线'] for row in report['hosts']], ['0/1', '1/1'])
        output = main.html(report)
        self.assertIn('&lt;test&gt;', output)
        self.assertNotIn('Watchdog', output)
        self.assertIn('Nginx 5xx 0', output)
        self.assertIn('95.0% /data', output)
        self.assertIn('未找到平台配置备份', output)

    @patch('collect.request', side_effect=TimeoutError())
    def test_outage_still_writes_report(self, request):
        with tempfile.TemporaryDirectory() as folder, patch('sys.argv', ['inspect', '--output', folder]):
            self.assertEqual(main.main(), 2)
            data = json.loads(next(Path(folder).glob('*.json')).read_text(encoding='utf-8'))
            self.assertGreater(data['summary']['未知项'], 0)
            self.assertEqual(data['summary']['主机采集在线'], '未知')
            self.assertNotIn('未发现服务', next(Path(folder).glob('*.html')).read_text(encoding='utf-8'))

    def test_backup_age(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'monitoring-config.test.tar.gz'
            with tarfile.open(path, 'w:gz') as archive:
                for name in ['docker-compose.yml', 'prometheus/inventory.json']:
                    archive.addfile(tarfile.TarInfo(name))
            self.assertEqual(collect.backup_status(path.parent, datetime.fromtimestamp(path.stat().st_mtime))[0], '正常')
            self.assertEqual(collect.backup_status(path.parent, datetime.fromtimestamp(path.stat().st_mtime + 27*3600))[0], '异常')

    @patch('collect.request', return_value=[])
    @patch('collect.query', side_effect=sample_query)
    @patch('main.render', return_value={})
    @patch('main.json.loads', return_value=HOSTS)
    def test_strict(self, loads, render, query, request):
        with tempfile.TemporaryDirectory() as folder, patch('sys.argv', ['inspect', '--output', folder]):
            self.assertEqual(main.main(), 0)
            with patch('sys.argv', ['inspect', '--strict', '--output', folder]):
                self.assertEqual(main.main(), 1)

    @patch('main.urlopen', side_effect=TimeoutError())
    @patch('collect.request', return_value=[])
    @patch('collect.query', side_effect=sample_query)
    @patch.dict('os.environ', INSPECTION_WEBHOOK_URL='https://example.invalid')
    def test_notify_after_save(self, query, request, notify):
        with tempfile.TemporaryDirectory() as folder, patch('sys.argv', ['inspect', '--notify', '--output', folder]):
            with self.assertRaises(TimeoutError):
                main.main()
            self.assertTrue(next(Path(folder).glob('*.html')).is_file())
            self.assertIn('text', json.loads(notify.call_args.args[0].data))


if __name__ == '__main__':
    unittest.main()
