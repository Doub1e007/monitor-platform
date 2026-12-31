import argparse
import json
from pathlib import Path
import sys

from .daily import daily
from .engine import evaluate, rehearse
from .exporter import metrics
from .schedule import read_json
from .simulator import SCENARIOS, sample, sample_day


def main():
    parser = argparse.ArgumentParser(description='交易运维模拟回放 · 不连接交易系统，不发送委托')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--scenario', choices=SCENARIOS)
    source.add_argument('--input', type=Path, help='本地单账户、单标的模拟快照')
    source.add_argument('--list', action='store_true', help='列出演练场景')
    parser.add_argument('--calendar', type=Path, help='模拟时段表')
    parser.add_argument('--day', help='按交易日汇总所有时段，输入须为快照数组')
    parser.add_argument('--profile', type=Path, help='独立的预期基线和阈值')
    parser.add_argument('--format', choices=('summary', 'json', 'snapshot', 'metrics'), default='summary')
    parser.add_argument('--strict', action='store_true', help='异常返回 1，结论未知返回 2')
    args = parser.parse_args()
    if args.list:
        for key, title in SCENARIOS.items():
            print(f'{key:22} {title}')
        return 0
    scenario = args.scenario or 'healthy'
    if args.day and (args.scenario or args.format == 'metrics'):
        parser.error('整日回放不能指定单个场景或输出单时点指标')
    if args.format == 'snapshot':
        if args.input or args.strict or args.calendar or args.profile:
            parser.error('snapshot 仅用于导出内置模拟快照')
        if args.day and args.day != '2026-12-30':
            parser.error('内置模拟交易日为 2026-12-30')
        print(json.dumps(sample_day() if args.day else sample(scenario), ensure_ascii=False, indent=2))
        return 0
    profile = read_json(args.profile) if args.profile else None
    windows = read_json(args.calendar) if args.calendar else None
    if args.day:
        report = daily(args.day, read_json(args.input) if args.input else sample_day(), profile, windows)
    elif args.input or args.calendar or args.profile:
        report = evaluate(read_json(args.input) if args.input else sample(scenario), profile, windows)
    else:
        report = rehearse(scenario)
    if args.format == 'json':
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    elif args.format == 'metrics':
        print(metrics(report), end='')
    elif args.day:
        print(f"[整日模拟] {args.day} · 时段覆盖 {report['covered']}/{report['expected']} · {report['status'].upper()}")
        for period in report['periods']:
            print(f"{period['status'].upper():7} {period['phase']} · {period['start']} · {period['samples']} 份快照")
            for issue in period['issues']:
                print(f"  {issue['at']} {issue['title']}：{issue['detail']}")
    else:
        print(f"[模拟回放] {report['as_of']} · {report['phase']} · 交易日 {report['day'] or '—'} · {report['status'].upper()}")
        for row in report['checks']:
            if row['status'] != 'skip':
                print(f"{row['status'].upper():7} {row['title']}：{row['detail']} {row['action']}")
    return {'unknown': 2, 'p0': 1, 'p1': 1}.get(report['status'], 0) if args.strict else 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError) as error:
        print(f'回放无效：{error}', file=sys.stderr)
        sys.exit(2)
