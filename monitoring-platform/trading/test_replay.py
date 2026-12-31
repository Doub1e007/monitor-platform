import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from .daily import daily
from .engine import evaluate, rehearse
from .exporter import metrics
from .orders import Conflict, review
from .schedule import ROOT, instant, read_json, session
from .simulator import SCENARIOS, sample, sample_day


def states(report):
    return {item['key']: item['status'] for item in report['checks']}


class ReplayTest(unittest.TestCase):
    def test_entire_scenario_catalog(self):
        expected = {
            'ok': ['healthy', 'night', 'pause', 'pre', 'afternoon', 'post', 'duplicate_fill'],
            'closed': ['closed'],
            'unknown': ['uncovered', 'stale_ledger'],
            'p0': ['dual_writer', 'version_drift', 'risk_down', 'risk_drift', 'duplicate_order',
                   'ack_timeout', 'cancel_timeout', 'conflicting_fill', 'fill_break', 'position_break',
                   'cash_break', 'outstanding'],
            'p1': ['wrong_day', 'missing_subscription', 'stale_quote', 'slow_quote', 'sequence_gap',
                   'book_mismatch', 'gateway_down', 'clock_drift', 'stalled', 'settlement_missing'],
        }
        self.assertCountEqual(SCENARIOS, [name for names in expected.values() for name in names])
        for status, names in expected.items():
            for name in names:
                with self.subTest(scenario=name):
                    report = rehearse(name)
                    self.assertEqual(report['status'], status)
                    self.assertEqual(report['mode'], 'simulation')
                    self.assertEqual(len(states(report)), sum(report['counts'].values()))
                    self.assertEqual(report, rehearse(name))

    def test_night_and_session_boundaries(self):
        night = rehearse('night')
        self.assertEqual(night['day'], '2026-12-30')
        self.assertTrue(night['as_of'].startswith('2026-12-29'))
        windows = read_json(ROOT / 'calendar.json')
        self.assertEqual(session(windows, instant('2026-12-30T01:00:00Z'))['phase'], 'live')
        self.assertEqual(session(windows, instant('2026-12-30T11:30:00+08:00'))['phase'], 'pause')
        self.assertIsNone(session(windows, instant('2026-12-30T18:00:00+08:00')))
        self.assertEqual(states(rehearse('pause'))['quote_0'], 'skip')
        self.assertEqual(states(rehearse('pause'))['position'], 'ok')
        self.assertEqual(states(rehearse('uncovered'))['calendar'], 'unknown')
        with self.assertRaises(ValueError):
            session(windows + windows, instant(night['as_of']))
        with self.assertRaises(ValueError):
            instant('2026-12-30T09:00:00')

    def test_daily_coverage_and_incidents(self):
        day = '2026-12-30'
        snapshots = sample_day()
        self.assertEqual(daily(day, snapshots)['status'], 'ok')
        self.assertEqual(daily(day, snapshots[1:])['status'], 'unknown')
        self.assertEqual(daily(day, [])['covered'], 0)
        snapshots[2] = sample('position_break')
        self.assertEqual(daily(day, snapshots)['status'], 'p0')
        with self.assertRaises(ValueError):
            daily(day, snapshots[::-1])
        with self.assertRaises(ValueError):
            daily(day, [sample('closed')])

    def test_daily_detects_consistent_but_rewritten_snapshots(self):
        snapshots = sample_day()
        snapshots[-1]['events'][0]['instruction'] = 'I-02'
        self.assertEqual(evaluate(snapshots[-1])['status'], 'ok')
        result = daily('2026-12-30', snapshots)
        self.assertEqual(result['status'], 'p0')
        self.assertEqual(result['periods'][-1]['issues'][0]['key'], 'continuity')

    def test_activity_while_closed(self):
        snapshot = sample('closed')
        snapshot['events'] = [dict(kind='sent', at=snapshot['as_of'])]
        self.assertEqual(evaluate(snapshot)['status'], 'p0')

    def test_missing_data_cannot_pass(self):
        for field in ('risk', 'strategy', 'gateway', 'scope', 'local', 'broker', 'events', 'feeds', 'clock_ms'):
            with self.subTest(field=field):
                snapshot = sample('healthy')
                del snapshot[field]
                self.assertNotEqual(evaluate(snapshot)['status'], 'ok')
        snapshot = sample('healthy')
        snapshot['risk']['online'] = 'true'
        self.assertEqual(states(evaluate(snapshot))['risk'], 'p0')
        snapshot['mode'] = 'production'
        with self.assertRaises(ValueError):
            evaluate(snapshot)

    def test_freshness_and_independent_configuration(self):
        profile = read_json(ROOT / 'profile.json')
        profile['limits']['transport_ms'] = 2
        report = states(evaluate(sample('healthy'), profile))
        self.assertEqual(report['quote_0'], 'p1')
        self.assertEqual(report['cross_feed'], 'unknown')
        self.assertEqual(states(rehearse('stalled'))['strategy'], 'ok')
        self.assertEqual(states(rehearse('stalled'))['compute'], 'p1')
        self.assertEqual(states(rehearse('clock_drift'))['quote_1'], 'unknown')
        for sequence in ([1, 2, 2], [1, 2, 1], [1, 2, 5]):
            snapshot = sample('healthy')
            snapshot['feeds']['MD-A']['sequence'] = sequence
            self.assertEqual(states(evaluate(snapshot))['quote_0'], 'p1')

    def test_pending_cancel_and_duplicate_execution(self):
        for scenario in ('healthy', 'duplicate_fill'):
            result = rehearse(scenario)
            self.assertEqual(result['orders'][0]['filled'], 3)
            self.assertEqual(result['orders'][0]['state'], 'canceled')
            self.assertEqual(states(result)['position'], 'ok')
        result = rehearse('cancel_timeout')
        self.assertEqual(result['orders'][0]['state'], 'cancel_pending')
        self.assertEqual(states(result)['pending'], 'p0')
        conflict = rehearse('conflicting_fill')
        self.assertEqual(states(conflict)['journal'], 'p0')
        self.assertEqual(conflict['orders'], [])
        self.assertEqual(conflict['timeline'][-1]['qty'], 4)

    def test_terminal_fills_and_rejected_cancel(self):
        snapshot = sample('healthy')
        events = snapshot['events']
        now = instant(snapshot['as_of'])
        limits = read_json(ROOT / 'profile.json')['limits']
        events[-1]['kind'] = 'cancel_rejected'
        self.assertEqual(review(events, now, limits)['orders']['O-01']['state'], 'partial')
        events[3]['qty'] = 10
        self.assertEqual(review(events[:4], now, limits)['orders']['O-01']['state'], 'filled')
        events[3]['qty'] = 11
        with self.assertRaises(Conflict):
            review(events, now, limits)
        events[3]['qty'] = 3
        events[3]['at'] = events[0]['at']
        with self.assertRaises(Conflict):
            review(events, now, limits)

    def test_account_cutoff_and_ledger_integrity(self):
        for field, value in [('account', 'OTHER'), ('day', '2026-12-29'), ('as_of', '2026-12-30T10:32:14+08:00')]:
            snapshot = sample('healthy')
            snapshot['broker'][field] = value
            result = states(evaluate(snapshot))
            for key in ('orders', 'fills', 'position', 'cash'):
                self.assertEqual(result[key], 'unknown')
        snapshot = sample('healthy')
        snapshot['events'][0]['account'] = 'OTHER'
        self.assertEqual(states(evaluate(snapshot))['journal'], 'p0')
        snapshot = sample('healthy')
        snapshot['broker']['orders'] *= 2
        self.assertEqual(states(evaluate(snapshot))['orders'], 'p0')
        snapshot['local']['balance_cents'] = 850000.0
        self.assertEqual(states(evaluate(snapshot))['cash'], 'unknown')

    def test_low_cardinality_and_separate_labels(self):
        output = metrics(rehearse('position_break'))
        self.assertIn('trading_sim_check{check="position",result="p0"} 1', output)
        for value in ('SIM-01', 'O-01', 'F-01', 'I-01', 'DEMO-X', 'position_break'):
            self.assertNotIn(value, output)

    def test_cli_external_snapshot_and_exit_codes(self):
        def run(*args):
            return subprocess.run([sys.executable, '-B', '-m', 'trading', *args], cwd=ROOT.parent,
                                  capture_output=True, timeout=15)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'simulation.json'
            path.write_bytes(run('--scenario', 'position_break', '--format', 'snapshot').stdout)
            result = run('--input', str(path), '--strict', '--format', 'json')
            self.assertEqual(result.returncode, 1)
            self.assertEqual(states(json.loads(result.stdout))['position'], 'p0')
            path.write_bytes(b'{}')
            self.assertEqual(run('--input', str(path)).returncode, 2)
        self.assertEqual(run('--strict', '--scenario', 'uncovered').returncode, 2)
        self.assertEqual(run('--strict', '--scenario', 'pre').returncode, 0)
