from datetime import timedelta

from .schedule import instant


SCENARIOS = {
    'healthy': '盘中 · 撤单期间部分成交',
    'pre': '盘前 · 就绪检查',
    'night': '夜盘 · 跨自然日',
    'pause': '午间 · 暂停行情',
    'afternoon': '午后 · 核对当日累计成交',
    'post': '盘后 · 对账完成',
    'closed': '休市 · 无行情',
    'wrong_day': '盘前 · 柜台交易日错误',
    'missing_subscription': '盘前 · 漏订阅',
    'stale_quote': '行情 · 连接正常但断流',
    'slow_quote': '行情 · 传输延迟',
    'sequence_gap': '行情 · 序列缺口',
    'book_mismatch': '行情 · 双源报价偏离',
    'gateway_down': '网关 · 会话中断',
    'clock_drift': '系统 · 时钟偏差',
    'stalled': '策略 · 心跳正常但计算停滞',
    'version_drift': '盘前 · 参数版本漂移',
    'dual_writer': '主备 · 双实例持有执行权',
    'risk_down': '风控 · 服务不可用',
    'risk_drift': '风控 · 规则版本不符',
    'duplicate_order': '委托 · 指令重复',
    'ack_timeout': '委托 · 确认超时',
    'cancel_timeout': '撤单 · 结果未知',
    'duplicate_fill': '成交 · 重复回报去重',
    'conflicting_fill': '成交 · 同编号内容冲突',
    'fill_break': '对账 · 成交价格不符',
    'position_break': '对账 · 持仓差异',
    'cash_break': '对账 · 资金差异',
    'stale_ledger': '对账 · 柜台快照过期',
    'settlement_missing': '盘后 · 结算文件缺失',
    'outstanding': '盘后 · 未完结订单',
    'uncovered': '日历 · 时段未配置',
}

TIMES = {
    'afternoon': '2026-12-30T14:00:00',
    'pre': '2026-12-30T08:55:00', 'night': '2026-12-29T21:30:00',
    'pause': '2026-12-30T12:00:00', 'post': '2026-12-30T15:30:00',
    'closed': '2027-01-02T10:00:00', 'uncovered': '2026-12-30T20:00:00',
}


def sample(scenario):
    if scenario not in SCENARIOS:
        raise ValueError('未知演练场景')
    phase = scenario
    if scenario in ('wrong_day', 'missing_subscription', 'version_drift'):
        phase = 'pre'
    elif scenario in ('settlement_missing', 'outstanding'):
        phase = 'post'
    now = instant(TIMES.get(phase, '2026-12-30T10:32:15') + '+08:00')

    def ago(milliseconds):
        return (now - timedelta(milliseconds=milliseconds)).isoformat(timespec='milliseconds')

    scope = dict(account='SIM-01', instrument='DEMO-X', day='2026-12-30')
    gateway = dict(connected=True, authenticated=True, logged_in=True, settlement_confirmed=True,
                   heartbeat=ago(120), day=scope['day'], account=scope['account'])
    feeds = {name: dict(connected=True, subscribed=['DEMO-X'], source=ago(20), received=ago(17),
                        sequence=[71, 72, 73], bid=5000, ask=5001) for name in ('MD-A', 'MD-B')}
    strategy = dict(name='DEMO-01', version='v2.1', model='model-03', parameters='params-10',
                    heartbeat=ago(80), computed=ago(150), initialized=True, writers=['sim-primary'])
    risk = dict(online=True, loaded=True, bypass=False, rules='risk-07', heartbeat=ago(100))
    events = [
        dict(order='O-01', kind='sent', at=ago(5500), instruction='I-01', side='buy', qty=10),
        dict(order='O-01', kind='accepted', at=ago(5400)),
        dict(order='O-01', kind='cancel_requested', at=ago(4000)),
        dict(order='O-01', kind='fill', at=ago(3900), execution='F-01', qty=3, ticks=5001),
        dict(order='O-01', kind='canceled', at=ago(3700)),
    ]
    local = dict(scope, as_of=ago(50), opening=5, position=8, balance_cents=850000)
    broker = dict(scope, as_of=ago(50), position=8, balance_cents=850000, settled=True,
                  orders=[dict(order='O-01', side='buy', state='canceled', qty=10, filled=3)],
                  fills=[dict(order='O-01', execution='F-01', qty=3, ticks=5001)])
    if phase in ('pre', 'closed', 'night'):
        events.clear()
        local.update(position=5)
        broker.update(position=5, orders=[], fills=[])
    elif phase in ('pause', 'afternoon', 'post'):
        morning = instant('2026-12-30T10:32:15+08:00')
        for event in events:
            event['at'] = (instant(event['at']) - (now - morning)).isoformat(timespec='milliseconds')
    if phase in ('pause', 'pre', 'post', 'closed'):
        for feed in feeds.values():
            feed.update(source=ago(1800000), received=ago(1799999))
        strategy['computed'] = ago(1800000)
    if scenario == 'wrong_day':
        gateway['day'] = '2026-12-29'
    elif scenario == 'missing_subscription':
        feeds['MD-B']['subscribed'] = []
    elif scenario == 'stale_quote':
        feeds['MD-A'].update(source=ago(9000), received=ago(8997))
    elif scenario == 'slow_quote':
        feeds['MD-A']['source'] = ago(350)
    elif scenario == 'sequence_gap':
        feeds['MD-B']['sequence'] = [71, 73, 74]
    elif scenario == 'book_mismatch':
        feeds['MD-B'].update(bid=5020, ask=5021)
    elif scenario == 'gateway_down':
        gateway['logged_in'] = False
    elif scenario == 'stalled':
        strategy['computed'] = ago(9000)
    elif scenario == 'version_drift':
        strategy['parameters'] = 'params-09'
    elif scenario == 'dual_writer':
        strategy['writers'].append('sim-backup')
    elif scenario == 'risk_down':
        risk['online'] = False
    elif scenario == 'risk_drift':
        risk['rules'] = 'risk-06'
    elif scenario == 'duplicate_order':
        events.append(dict(events[0], order='O-02', at=ago(3000)))
    elif scenario == 'ack_timeout':
        events = events[:1]
    elif scenario == 'cancel_timeout':
        events.pop()
    elif scenario in ('duplicate_fill', 'conflicting_fill'):
        events.append(dict(events[3], at=ago(3000), qty=3 if scenario == 'duplicate_fill' else 4))
    elif scenario == 'fill_break':
        broker['fills'][0]['ticks'] += 1
    elif scenario == 'position_break':
        broker['position'] = 10
    elif scenario == 'cash_break':
        broker['balance_cents'] += 100
    elif scenario == 'stale_ledger':
        broker['as_of'] = ago(30000)
    elif scenario == 'settlement_missing':
        broker['settled'] = False
    elif scenario == 'outstanding':
        events = events[:2]
        broker.update(position=5, fills=[], orders=[dict(order='O-01', side='buy', state='accepted', qty=10, filled=0)])
        local.update(position=5)
    return dict(mode='simulation', as_of=ago(0), scope=scope, gateway=gateway, feeds=feeds,
                strategy=strategy, risk=risk, events=events, local=local, broker=broker,
                clock_ms=22 if scenario == 'clock_drift' else 1)


DAY_SCENARIOS = ('night', 'pre', 'healthy', 'pause', 'afternoon', 'post')


def sample_day():
    return [sample(name) for name in DAY_SCENARIOS]
