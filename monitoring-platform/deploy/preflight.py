import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'webhook'))
from duty import schedule


def usable_url(value, https=True):
    if not isinstance(value,str) or any(char.isspace() for char in value):
        return False
    parsed = urlsplit(value or '')
    host = (parsed.hostname or '').rstrip('.')
    return (parsed.scheme in (('https',) if https else ('http', 'https')) and host and parsed.username is None
            and parsed.port != 0 and not host.startswith('127.')
            and host not in {'0.0.0.0', '127.0.0.1', '::1', 'nginx', 'localhost', 'example.com', 'example.org'}
            and not host.endswith(('.invalid', '.example', '.localhost', '.example.com', '.example.org')))


def validate(config, targets, state, available):
    services = config['services']
    env = services['webhook-receiver']['environment']
    mode = env['DEPLOY_ENV']
    if mode not in ('demo', 'test', 'production'):
        raise ValueError('DEPLOY_ENV 只能为 demo、test 或 production')
    if mode != 'production':
        return mode
    errors = []
    password = services['grafana']['environment'].get('GF_SECURITY_ADMIN_PASSWORD', '')
    if (len(password.strip()) < 12 or len(set(password.strip())) < 5
            or password.strip().lower().startswith(('admin123','change_me','changeme','password','123456','qwerty'))):
        errors.append('请设置独立的 Grafana 管理密码（至少 12 位）')
    if env.get('NOTIFY_MODE') != 'production':
        errors.append('禁止演示通知')
    try:
        routes = json.loads(env.get('NOTIFY_ROUTES') or '{}')
        if not isinstance(routes, dict) or not {'default', 'escalation'} <= routes.keys():
            raise ValueError
        schedule(env.get('DUTY_ROSTER'), routes)
        for name, channel in routes.items():
            if not usable_url(channel['url']) or channel.get('type', 'json') not in ('json', 'wecom', 'feishu', 'dingtalk'):
                raise ValueError
            if name != 'escalation' and channel['url'] == routes['escalation']['url']:
                raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError):
        errors.append('请配置有效且独立的 HTTPS 主备通知渠道并检查值班表')
    if not all(usable_url(env.get(key)) for key in ('RUNBOOK_URL', 'DASHBOARD_URL')):
        errors.append('看板和手册须使用可访问的 HTTPS 地址')
    if not any(usable_url(url, False) for group in targets for url in group['targets']):
        errors.append('至少配置一个非示例业务入口')
    for name, service in services.items():
        for port in service.get('ports', []):
            if port.get('host_ip') not in ('127.0.0.1', '::1'):
                errors.append(f'{name} 端口必须仅绑定本机并经受控代理访问')
    if available < 20 * 1024**3:
        errors.append('项目所在磁盘剩余不足 20 GiB')
    policy = env.get('REMOTE_BACKUP_POLICY', 'required')
    if policy not in ('warn', 'required'):
        errors.append('REMOTE_BACKUP_POLICY 只能为 warn 或 required')
    if not (state.get('monitoring_backup_remote_enabled') == 1 and state.get('monitoring_backup_remote_success') == 1
            and 0 <= time.time() - state.get('monitoring_backup_remote_last_success_seconds', 0) <= 93600):
        if policy == 'required':
            errors.append('缺少近期异地备份成功凭据')
        else:
            print('警告：未确认 26 小时内异地备份成功', file=sys.stderr)
    if errors:
        raise ValueError('；'.join(errors))
    return mode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state-dir', type=Path, default=ROOT / 'prometheus/textfile')
    state = parser.parse_args().state_dir / 'backup.prom'
    metrics = {name: int(value) for name, value in (line.split() for line in state.read_text().splitlines())} if state.is_file() else {}
    targets = json.loads((ROOT / 'prometheus/targets/business.json').read_text(encoding='utf8'))
    print(validate(json.load(sys.stdin), targets, metrics, shutil.disk_usage(ROOT).free))


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError) as error:
        sys.exit(str(error) if type(error) is ValueError else '无法读取有效的 Compose 配置或备份指标')
