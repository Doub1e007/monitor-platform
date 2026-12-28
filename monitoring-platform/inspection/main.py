import argparse
from datetime import datetime
from html import escape
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.request import Request, urlopen

from collect import ROOT, collect

sys.path.insert(0, str(ROOT / 'deploy'))
from inventory import render


def summarize(report):
    issues = [row for row in report['rows'] if row['status'] in ('异常', '未知')]
    online = sum(host['主机采集'] == '在线' for host in report['hosts'])
    unknown = sum(row['status'] == '未知' for row in issues)
    coverage = f"{online}/{len(report['hosts'])}"
    if all(host['主机采集'] == '缺失' for host in report['hosts']):
        coverage = '未知'
    report['summary'] = {'主机采集在线': coverage, '异常项': len(issues) - unknown, '未知项': unknown}
    title = '每日运维巡检 · ' + report['time'][:10]
    text = [title, ' ｜ '.join(f'{key} {value}' for key, value in report['summary'].items())]
    text.extend(f"[{row['status']}] {row['section']}：{row['detail']}" for row in issues[:8])
    if len(issues) > 8:
        text.append(f'另有 {len(issues) - 8} 项，请查看完整日报')
    text.append(report['day'] + ' 统计')
    text.extend(row['detail'] for row in report['rows'] if row['status'] == '统计' and row['section'].startswith('昨日'))
    return '\n'.join(text)


def html(report):
    cards = ''.join(f'<section>{key}<b>{value}</b></section>' for key, value in report['summary'].items())
    headers = ''.join(f'<th>{key}</th>' for key in report['hosts'][0])
    hosts = ''.join('<tr>' + ''.join(f'<td>{escape(value)}</td>' for value in host.values()) + '</tr>' for host in report['hosts'])
    rows = []
    for item in sorted(report['rows'], key=lambda row: ['异常', '未知', '正常', '统计'].index(row['status'])):
        color = {'异常': '#b52c25', '未知': '#995603', '正常': '#08745a', '统计': '#285e89'}[item['status']]
        rows.append(f'<tr><td style="color:{color}"><strong>{item["status"]}</strong></td>'
                    f'<td>{escape(item["section"])}</td><td>{escape(item["detail"])}</td></tr>')
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>每日运维巡检 · {report['time'][:10]}</title>
<style>
body{{max-width:1120px;margin:3em auto;padding:0 4%;font:15px/1.6 system-ui;color:#173044;background:#f4f7fa}}
header{{display:flex;gap:12px}}section{{padding:16px;flex:1;background:#153a4c;color:white;border-radius:8px}}
b{{display:block;font-size:28px}}div{{overflow:auto}}table{{background:white;width:100%;border-collapse:collapse}}
th,td{{padding:10px;text-align:left;border-bottom:1px solid #d7e1eb}}th{{background:#dfeaf0;white-space:nowrap}}
td:first-child{{white-space:nowrap}}p{{color:#516578}}h2{{font-size:19px;margin-top:28px}}
@media print{{body{{margin:0}}section{{color:black}}tr{{break-inside:avoid}}}}
</style><h1>每日运维巡检</h1><p>快照 {report['time']}　·　昨日统计 {report['day']}（服务器本地时间）</p>
<header>{cards}</header><h2>巡检结果与昨日统计</h2><div><table><tr><th>状态</th><th>检查对象</th><th>结果</th></tr>{''.join(rows)}</table></div>
<h2>主机与服务快照</h2><div><table><tr>{headers}</tr>{hosts}</table></div>
<p>CPU 为最近 5 分钟平均。服务按名称判断，不统计副本。未知表示缺少可靠数据；昨日统计仅覆盖已采集样本。异常项不是去重后的故障数。</p></html>'''


def save(path, content):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
        output.write(content)
    os.replace(output.name, path)


def notify(url, text):
    body = json.dumps({'text': text}, ensure_ascii=False).encode()
    request = Request(url, body, {'Content-Type': 'application/json'})
    with urlopen(request, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise ValueError('通知网关未确认')


def main(progress=None):
    parser = argparse.ArgumentParser(description='生成今日主机快照与昨日运维统计')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports')
    parser.add_argument('--notify', action='store_true', help='将摘要发送至 INSPECTION_WEBHOOK_URL')
    parser.add_argument('--strict', action='store_true', help='发现异常返回 1')
    args = parser.parse_args()
    now = datetime.now()
    hosts = json.loads((ROOT / 'prometheus/inventory.json').read_text(encoding='utf-8'))
    generated = render(hosts)
    report = collect(now, hosts, Path(os.environ.get('BACKUP_DIR', ROOT / 'backups')))
    for relative, expected in generated.items():
        path = ROOT / 'prometheus' / relative
        if not path.exists() or path.read_text(encoding='utf-8') != expected:
            report['rows'].append({'section': '资产清单', 'status': '异常', 'detail': relative + ' 未同步，请执行 monitor.sh inventory'})
    text = summarize(report)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    base = args.output / f'daily-{now.date()}'
    save(base.with_suffix('.json'), json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    save(base.with_suffix('.html'), html(report))
    if progress is not None:
        progress['unknown_items'] = report['summary']['未知项']
        progress['anomalies'] = report['summary']['异常项']
    print(text, '\n报告：', base.with_suffix('.html'), flush=True)
    if args.notify:
        if progress is not None:
            progress['notification_success'] = 0
        url = os.environ.get('INSPECTION_WEBHOOK_URL')
        if not url:
            parser.error('报告已保存，但未配置 INSPECTION_WEBHOOK_URL')
        notify(url, text)
        if progress is not None:
            progress['notification_success'] = 1
    if report['summary']['未知项']:
        return 2
    return 1 if args.strict and report['summary']['异常项'] else 0


def monitored_main(path):
    started = time.monotonic()
    last = 0
    if path.is_file():
        for line in path.read_text(encoding='utf8').splitlines():
            if line.startswith('inspection_last_success_timestamp_seconds '):
                last = int(line.split()[1])
    values = dict(last_run_timestamp_seconds=int(time.time()), last_success_timestamp_seconds=last,
                  running=1, exit_code=-1, execution_success=0, notification_success=-1)

    def publish():
        path.parent.mkdir(exist_ok=True, parents=True)
        save(path, ''.join(f'inspection_{key} {value}\n' for key, value in values.items()))
        path.chmod(0o644)

    publish()
    try:
        result = main(values)
        values.update(exit_code=result, execution_success=1, last_success_timestamp_seconds=int(time.time()))
        return result
    except BaseException:
        values['exit_code'] = 2
        raise
    finally:
        values.update(running=0, duration_seconds=round(time.monotonic()-started, 3))
        publish()


if __name__ == '__main__':
    try:
        if '--help' in sys.argv or '-h' in sys.argv:
            sys.exit(main())
        sys.exit(monitored_main(ROOT / 'prometheus/textfile/inspection.prom'))
    except (OSError, ValueError, HTTPException) as error:
        print(f'巡检执行失败：{type(error).__name__}，请检查清单、输出目录和通知网关', file=sys.stderr)
        sys.exit(2)
