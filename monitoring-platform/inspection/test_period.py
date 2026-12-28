from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from period import aggregate, bounds, html


class PeriodTest(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(bounds('monthly',date(2024,3,1)), (date(2024,2,1),date(2024,3,1)))
        self.assertEqual(bounds('weekly',date(2026,1,5)), (date(2025,12,29),date(2026,1,5)))

    def test_weighted_and_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            today = date(2026,1,5)
            root = Path(folder)
            for offset in range(7):
                day = today - timedelta(days=7-offset)
                data = {'day':str(day), 'summary':{'异常项':1,'未知项':0},
                        'business':{'<shop>':{'observed':5760,'expected':5760,'failed_seconds':15 if offset==2 else 0}},
                        'hosts':[{'主机':'web','最高磁盘':f'{80+offset}% /data'}]}
                path = root / f'daily-{day+timedelta(days=1)}.json'
                path.write_text(json.dumps(data))
            report = aggregate(root,'weekly',today)
            self.assertEqual(report['business']['<shop>']['verdict'],'达标')
            self.assertIn('+6.0 个百分点',html(report))
            self.assertIn('&lt;shop&gt;',html(report))
            path.write_text('{')
            partial = aggregate(root,'weekly',today)
            self.assertEqual(partial['missing'],['2026-01-04'])
            self.assertEqual(partial['business']['<shop>']['unknown_seconds'],86400)
            self.assertEqual(partial['business']['<shop>']['verdict'],'无法判定')
