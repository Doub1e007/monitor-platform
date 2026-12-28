"""Operator-approved, allowlisted recovery for local monitoring jobs only."""
import argparse
import getpass
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
TASKS = {'inspection':('InspectionFailed','InspectionMissing'), 'backup':('LocalBackupFailed','RemoteBackupFailed')}


def firing(task):
    query = 'ALERTS{alertstate="firing",alertname=~"'+'|'.join(TASKS[task])+'"}'
    connection = HTTPConnection('127.0.0.1', 9090, timeout=5)
    try:
        connection.request('GET','/api/v1/query?'+urlencode({'query':query}))
        reply = connection.getresponse()
        if reply.status != 200:
            raise ValueError('无法确认活动告警')
        payload = json.load(reply)
        if payload['status'] != 'success' or payload.get('warnings'):
            raise ValueError('告警查询不完整')
        return sorted({item['metric']['alertname'] for item in payload['data']['result']
                       if item['metric']['alertname'] in TASKS[task] and float(item['value'][1])==1})
    finally:
        connection.close()


def run(task, apply, reason):
    alerts = firing(task)
    if not alerts:
        print('未发现匹配的活动告警，无需处置')
        return 0
    command = ['bash','deploy/monitor.sh','inspect' if task=='inspection' else 'backup']
    print('匹配告警：', ', '.join(alerts), '；处置：', ' '.join(command))
    if not apply:
        print('仅预览；--apply --reason 原因 才执行一次')
        return 0
    if not reason.strip() or len(reason)>240:
        raise ValueError('请填写 1–240 字处置原因')
    if task=='backup' and 'RemoteBackupFailed' in alerts and not all(os.getenv(key) for key in ('BACKUP_REMOTE_HOST','BACKUP_REMOTE_DIR')):
        raise ValueError('未提供异地备份目标，拒绝仅执行本地备份')
    directory = ROOT / 'logs' / 'remediation'
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    path = directory / (task+'.jsonl')
    if path.exists() and time.time()-path.stat().st_mtime < 900:
        raise ValueError('同一任务 15 分钟内只允许处置一次')

    def record(status):
        with path.open('a',encoding='utf8') as output:
            print(json.dumps(dict(at=int(time.time()),actor=getpass.getuser(),task=task,alerts=alerts,
                                  reason=reason,status=status),ensure_ascii=False),file=output)

    record('started')
    result = 'failed'
    try:
        job = subprocess.run(command,cwd=ROOT)
        if job.returncode:
            return job.returncode
        for attempt in range(12):
            time.sleep(5)
            if not firing(task):
                result = 'verified'
                print('已复查，匹配告警不再触发')
                return 0
        result = 'still_firing'
        print('任务已执行，但告警未解除，请人工接手',file=sys.stderr)
        return 1
    finally:
        record(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', choices=TASKS)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--reason',default='')
    args = parser.parse_args()
    try:
        sys.exit(run(args.task,args.apply,args.reason))
    except (OSError,HTTPException,KeyError,TypeError,ValueError) as error:
        sys.exit(f'处置中止：{error}')
