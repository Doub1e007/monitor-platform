"""Roll up daily reports by the measured day, not the generation date."""
import argparse
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from html import escape
import json
import math
import os
from pathlib import Path
import sys

from main import ROOT, save, notify


def bounds(kind, today):
    if kind == 'weekly':
        end = today - timedelta(days=today.weekday())
        return end - timedelta(days=7), end
    end = today.replace(day=1)
    return (end - timedelta(days=1)).replace(day=1), end


def read_daily(path, day):
    data = json.loads(path.read_text(encoding='utf8'))
    if data['day'] != str(day) or not isinstance(data['business'], dict) or not isinstance(data['hosts'], list):
        raise ValueError('日期或日报内容不符')
    for name in ('异常项', '未知项'):
        if not isinstance(data['summary'][name], int) or data['summary'][name] < 0:
            raise ValueError('无效的日报统计')
    for sample in data['business'].values():
        if not all(isinstance(sample[name], int) and sample[name] >= 0 for name in ('observed','expected','failed_seconds')):
            raise ValueError('样本无效')
        if sample['observed'] > sample['expected'] or sample['failed_seconds'] > 15 * sample['observed']:
            raise ValueError('样本计数不一致')
    for host in data['hosts']:
        if not isinstance(host, dict) or not isinstance(host.get('主机'), str):
            raise ValueError('主机快照无效')
    return data


def aggregate(folder, kind, today):
    start, end = bounds(kind, today)
    days = (end - start).days
    title = '周报' if kind == 'weekly' else '月报'
    data = {'time':datetime.now().astimezone().isoformat(timespec='seconds'), 'start':str(start),
            'end':str(end-timedelta(days=1)), 'rows':[], 'business':{}, 'missing':[]}
    samples = defaultdict(list)
    trends = defaultdict(list)
    anomalies = unknown = 0
    for offset in range(days):
        day = start + timedelta(days=offset)
        path = folder / f'daily-{day+timedelta(days=1)}.json'
        try:
            report = read_daily(path, day)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            data['missing'].append(str(day))
            continue
        anomalies += report['summary']['异常项']
        unknown += report['summary']['未知项']
        for target, item in report['business'].items():
            samples[target].append(item)
        for host in report['hosts']:
            for field in ('CPU','内存','最高磁盘'):
                value, _, mount = str(host.get(field,'')).partition('%')
                try:
                    number = float(value)
                except ValueError:
                    continue
                if math.isfinite(number):
                    trends[host['主机'],field,mount.strip()].append((day, number))
    rows = data['rows']
    if data['missing']:
        rows.append(dict(section='日报缺失或损坏',status='未知',detail='、'.join(data['missing'])))
    total_seconds = int(datetime.combine(end,time.min).timestamp()-datetime.combine(start,time.min).timestamp())
    for target, items in sorted(samples.items()):
        observed = sum(item['observed'] for item in items)
        failed = sum(item['failed_seconds'] for item in items)
        coverage = min(1, observed * 15 / total_seconds)
        rate = 1 - failed / (observed * 15) if observed else None
        complete = len(items)==days and observed*15==total_seconds and all(item['observed']==item['expected'] for item in items)
        verdict = ('达标' if rate >= .999 else '未达标') if complete else '无法判定'
        ratio = f'{rate:.3%}' if rate is not None else '未知'
        data['business'][target] = dict(availability=rate,coverage=coverage,failed_seconds=failed,
                                        unknown_seconds=max(0,total_seconds-observed*15),verdict=verdict)
        rows.append(dict(section=target, status=('正常' if rate >= .999 else '异常') if complete else '未知',
                         detail=f'覆盖率 {coverage:.2%} · 采样可用率 {ratio} · 估算故障 {failed} 秒 · 99.9% 目标{verdict}'))
    if not samples:
        rows.append(dict(section='业务统计',status='未知',detail='未找到可用的业务采样记录'))
    for (host, field, mount), points in sorted(trends.items()):
        peak = max(value for day, value in points)
        change = points[-1][1] - points[0][1]
        trend = f'首末差 {change:+.1f} 个百分点' if len(points)>1 else '单次快照，无法判断趋势'
        rows.append(dict(section=f'{host} · {field} {mount}'.strip(), status='统计',
                         detail=f'{len(points)}/{days} 个快照 · 最高 {peak:.1f}% · {trend}'))
    data['summary'] = {'日报覆盖':f"{days-len(data['missing'])}/{days}", '累计异常项':anomalies, '累计未知项':unknown}
    data['title'] = f"运维{title} · {start} 至 {data['end']}"
    return data


def html(report):
    entries = ''.join(f'<tr><td>{escape(row["section"])}</td><td>{row["status"]}</td><td>{escape(row["detail"])}</td></tr>' for row in report['rows'])
    summary = ' ｜ '.join(f'{key} {value}' for key,value in report['summary'].items())
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{report['title']}</title><style>body{{font:15px/1.6 system-ui;margin:4% auto;padding:0 4%;max-width:1100px;color:#173044}}
table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:12px;border-bottom:1px solid #ddd;overflow-wrap:anywhere}}th{{background:#e2edf2}}</style>
<h1>{report['title']}</h1><p>{summary}</p><table><tr><th>对象</th><th>状态</th><th>统计</th></tr>{entries}</table>
<p>主机趋势来自统计日次日巡检时的快照，并非全天峰值。异常项按日报累加，不是独立事故数。缺少日报或采样时不判定达标。</p></html>'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=['weekly','monthly'])
    parser.add_argument('--as-of',type=date.fromisoformat, default=date.today())
    parser.add_argument('--output',type=Path,default=ROOT/'reports')
    parser.add_argument('--notify',action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True,mode=0o700)
    report = aggregate(args.output,args.kind,args.as_of)
    base = args.output / (args.kind+'-'+report['start'])
    save(base.with_suffix('.json'),json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2))
    save(base.with_suffix('.html'),html(report))
    summary = [report['title'], ' ｜ '.join(f'{key} {value}' for key,value in report['summary'].items())]
    issues = [row for row in report['rows'] if row['status'] in ('异常','未知')]
    summary.extend(row['section']+'：'+row['detail'] for row in issues[:6])
    print('\n'.join(summary),base.with_suffix('.html'))
    if args.notify:
        if not os.getenv('INSPECTION_WEBHOOK_URL'):
            parser.error('报告已生成，缺少 INSPECTION_WEBHOOK_URL')
        notify(os.environ['INSPECTION_WEBHOOK_URL'],'\n'.join(summary))
    return 2 if report['summary']['累计未知项'] or any(row['status']=='未知' for row in issues) else 0


if __name__ == '__main__':
    sys.exit(main())
