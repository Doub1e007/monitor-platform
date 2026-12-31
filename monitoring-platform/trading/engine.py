from .orders import Conflict, age, external_index, identifier, number, review
from .schedule import PHASES, ROOT, instant, read_json, session
from .simulator import SCENARIOS, sample


STATES = ('p0', 'p1', 'unknown', 'ok', 'skip')
LIMITS = ('clock_ms', 'quote_age_ms', 'transport_ms', 'spread_ticks', 'feed_skew_ms',
          'heartbeat_ms', 'compute_ms', 'ack_ms', 'cancel_ms', 'ledger_ms')


def require(condition, message):
    if not condition:
        raise Conflict(message)


def check_profile(profile):
    if profile['mode'] != 'simulation':
        raise ValueError('仅接受模拟基线')
    for key in ('account', 'instrument', 'strategy', 'writer', 'version', 'model', 'parameters', 'rules'):
        identifier(profile[key])
    feeds = profile['feeds']
    if not isinstance(feeds, list) or len(feeds) != 2 or len(set(map(identifier, feeds))) != 2:
        raise ValueError('需要两个独立的行情源标识')
    for key in LIMITS:
        number(profile['limits'][key], 1)


def evaluate(snapshot, profile=None, windows=None):
    if snapshot['mode'] != 'simulation':
        raise ValueError('仅接受模拟快照，禁止实盘输入')
    profile = read_json(ROOT / 'profile.json') if profile is None else profile
    check_profile(profile)
    limits = profile['limits']
    now = instant(snapshot['as_of'])
    window = session(read_json(ROOT / 'calendar.json') if windows is None else windows, now)
    phase = window['phase'] if window else 'unknown'
    day = window['day'] if window else None
    opened = phase not in ('unknown', 'closed')
    active = phase in ('live', 'night')
    prepare = active or phase == 'pre'
    checks = []

    def check(key, title, level, action, inspect, enabled=True):
        detail, status, result = '当前阶段不适用', 'skip', None
        if enabled:
            try:
                detail, result = inspect()
                status = 'ok'
            except Conflict as error:
                detail, status = str(error), level
            except (KeyError, TypeError, IndexError, ValueError, OverflowError):
                detail, status = '观测缺失、时间异常或字段格式不正确', 'unknown'
        checks.append(dict(key=key, title=title, status=status, detail=detail,
                           action=action if status not in ('ok', 'skip') else ''))
        return result

    def calendar():
        if not window:
            raise Conflict('日历未覆盖回放时刻，不能推断为休市')
        return f"{PHASES[phase]} · {day or '无交易日'}", None

    def closed_activity():
        if not isinstance(snapshot['events'], list):
            raise ValueError
        start = instant(window['start'])
        require(not any(instant(event['at']) >= start for event in snapshot['events']), '休市窗口存在订单活动')
        return '休市窗口无订单活动', None

    def scope():
        expected = dict(account=profile['account'], instrument=profile['instrument'], day=day)
        require(snapshot['scope'] == expected, '账户、标的或交易日与基线不符')
        return f"{profile['account']} · {profile['instrument']}", expected

    def clock():
        drift = abs(number(snapshot['clock_ms']))
        require(drift <= limits['clock_ms'], f'时钟偏差 {drift} ms，跨主机耗时不可信')
        return f'时钟偏差 {drift} ms', True

    def gateway():
        source = snapshot['gateway']
        require(source['day'] == day and source['account'] == profile['account'], '柜台账户或交易日不符')
        require(all(source[key] is True for key in ('connected', 'authenticated', 'logged_in')), '未连接、未认证或未登录')
        require(source['settlement_confirmed'] is True, '缺少必要的结算确认')
        delay = age(now, source['heartbeat'])
        require(delay <= limits['heartbeat_ms'], f'会话心跳已过期 {delay} ms')
        return f'已认证 · 心跳 {delay} ms · 交易日 {day}', None

    def subscriptions():
        for name in profile['feeds']:
            feed = snapshot['feeds'][name]
            require(feed['connected'] is True, f'{name} 未连接')
            if not isinstance(feed['subscribed'], list):
                raise ValueError
            require(profile['instrument'] in feed['subscribed'], f"{name} 未订阅 {profile['instrument']}")
        return '双源连接及订阅齐全', None

    def quote(name):
        feed = snapshot['feeds'][name]
        received = age(now, feed['received'])
        require(received <= limits['quote_age_ms'], f'{name} 已 {received} ms 未收到行情')
        sequence = feed['sequence']
        if not isinstance(sequence, list) or len(sequence) < 2:
            raise ValueError
        numbers = [number(value, 0) for value in sequence]
        for before, after in zip(numbers, numbers[1:]):
            require(after == before + 1, f'{name} 序列缺口、重复或乱序：{before} → {after}')
        bid, ask = number(feed['bid'], 1), number(feed['ask'], 1)
        require(bid <= ask, f'{name} 买卖盘口交叉')
        if not clock_ok:
            raise ValueError
        source = age(now, feed['source'])
        transport = age(instant(feed['received']), feed['source'])
        require(source <= limits['quote_age_ms'] and transport <= limits['transport_ms'],
                f'{name} 行情年龄 {source} ms · 传输 {transport} ms')
        return f'买 / 卖 {bid} / {ask} · 传输 {transport} ms · 序列 {numbers[-1]}', (source, bid, ask)

    def compare_quotes():
        first, second = quotes
        if first is None or second is None or abs(first[0] - second[0]) > limits['feed_skew_ms']:
            raise ValueError('报价不完整或采样时刻相差过大，不可比较')
        spread = max(abs(first[index] - second[index]) for index in (1, 2))
        require(spread <= limits['spread_ticks'], f'双源报价偏离 {spread} 个最小价位')
        return f'双源最大差异 {spread} 个最小价位', None

    def strategy():
        instance = snapshot['strategy']
        require(instance['initialized'] is True and instance['name'] == profile['strategy'], '策略未初始化或实例不符')
        for key in ('version', 'model', 'parameters'):
            require(instance[key] == profile[key], f"{key} 与审批基线 {profile[key]} 不符")
        require(age(now, instance['heartbeat']) <= limits['heartbeat_ms'], '策略心跳过期')
        return ' · '.join(instance[key] for key in ('name', 'version', 'model', 'parameters')), None

    def compute():
        delay = age(now, snapshot['strategy']['computed'])
        require(delay <= limits['compute_ms'], f'已 {delay} ms 未完成计算')
        return f'{delay} ms 前完成计算，不依赖是否产生信号', None

    def writer():
        owners = snapshot['strategy']['writers']
        require(owners == [profile['writer']], '执行权缺失、重叠或归属异常')
        return f"唯一执行主体 · {owners[0]}", None

    def risk():
        source = snapshot['risk']
        require(source['online'] is True and source['loaded'] is True and source['bypass'] is False, '风控离线、未加载或存在旁路')
        require(source['rules'] == profile['rules'], '风控规则版本与审批基线不符')
        require(age(now, source['heartbeat']) <= limits['heartbeat_ms'], '风控心跳过期')
        return f"规则 {source['rules']} · 已加载 · 无旁路", None

    def journal():
        for event in snapshot['events']:
            if not isinstance(event, dict):
                raise ValueError
            require(all(event.get(key, snapshot['scope'][key]) == snapshot['scope'][key]
                        for key in ('account', 'instrument', 'day')), '回报所属账户、标的或交易日不符')
        summary = review(snapshot['events'], now, limits, phase == 'post')
        return f"{len(summary['orders'])} 笔委托 · {len(summary['fills'])} 笔有效成交 · 去重 {summary['repeats']} 次", summary

    def pending():
        if book is None:
            raise ValueError
        require(not book['pending'], '；'.join(sorted(set(book['pending']))))
        return '无超时或盘后未完结委托', None

    def freshness():
        if expected_scope is None:
            raise ValueError
        local, broker = snapshot['local'], snapshot['broker']
        for source in (local, broker):
            require(all(source[key] == value for key, value in expected_scope.items()), '账本账户、标的或交易日不符')
            require(age(now, source['as_of']) <= limits['ledger_ms'], '内部或柜台快照已过期')
        cutoff = instant(local['as_of'])
        require(cutoff == instant(broker['as_of']), '内部和柜台快照不是同一对账截面')
        require(all(instant(event['at']) <= cutoff for event in snapshot['events']), '有回报晚于账本截面')
        return '同一账户、标的、交易日与对账截面', (local, broker)

    def reconcile(kind):
        if not ledgers or (book is None and kind != 'cash'):
            raise ValueError
        local, broker = ledgers
        if kind in ('orders', 'fills'):
            if kind == 'orders':
                rows = external_index(broker[kind], 'order', ('order', 'side', 'state', 'qty', 'filled'))
            else:
                rows = external_index(broker[kind], 'execution', ('order', 'qty', 'ticks'))
            differing = set(rows) ^ set(book[kind])
            differing.update(key for key in rows.keys() & book[kind].keys() if rows[key] != book[kind][key])
            require(not differing, f'{len(differing)} 笔缺失或内容不符')
            return f'逐笔核对 {len(rows)} 条，内容一致', None
        if kind == 'position':
            derived = number(local['opening']) + book['net']
            internal, external = number(local['position']), number(broker['position'])
            detail = f'成交推算 {derived} · 内部 {internal} · 柜台 {external}'
            require(derived == internal == external, detail)
            return detail, None
        internal, external = number(local['balance_cents']), number(broker['balance_cents'])
        require(internal == external, f'内部与柜台余额差 {internal - external} 分')
        return '余额差 0 分', None

    def settlement():
        if not ledgers:
            raise ValueError
        require(ledgers[1]['settled'] is True, '缺少盘后结算记录')
        return '结算记录已到达', None

    check('calendar', '交易日历', 'unknown', '补齐经核对的时段，不能按自然日推断。', calendar)
    check('closed_activity', '休市活动', 'p0', '核对交易日历与真实委托来源。', closed_activity, phase == 'closed')
    expected_scope = check('scope', '账户与标的', 'p0', '核对账户、标的和交易日。', scope, opened)
    clock_ok = check('clock', '时间同步', 'p1', '核查时间源，暂停跨主机延迟判断。', clock, opened)
    check('gateway', '柜台会话', 'p1', '核对登录、认证、交易日和结算确认。', gateway, prepare)
    check('subscriptions', '行情订阅', 'p1', '对照预期订阅与连接回执。', subscriptions, prepare)
    quotes = [check(f'quote_{index}', name, 'p1', '核查源时间戳、序号和传输链路。',
                    lambda: quote(name), active) for index, name in enumerate(profile['feeds'])]
    check('cross_feed', '双源比对', 'p1', '确认快照可比后再核对盘口。', compare_quotes, active)
    check('strategy', '策略实例', 'p0', '核对部署清单和获批版本。', strategy, prepare)
    check('compute', '计算循环', 'p1', '检查主循环进度，不能只看进程存活。', compute, active)
    check('writer', '执行权归属', 'p0', '通知交易和风控负责人核验唯一执行权，不自动切主。', writer, opened)
    check('risk', '独立风控', 'p0', '立即联系风控核验控制状态，不以心跳作放行依据。', risk, opened)
    book = check('journal', '订单事件流', 'p0', '保留原始事件并核对回报顺序与编号。', journal, opened)
    check('pending', '订单时限', 'p0', '独立核对委托与成交，禁止盲目重发。', pending, opened)
    ledgers = check('cutoff', '对账截面', 'unknown', '重新取得同一时刻的完整快照。', freshness, opened)
    for kind, title in [('orders', '委托对账'), ('fills', '成交对账'), ('position', '持仓对账'), ('cash', '资金对账')]:
        check(kind, title, 'p0', '保留双侧快照，转交交易和风控人员复核差异。', lambda: reconcile(kind), opened)
    check('settlement', '盘后结算', 'p1', '向清算负责人核对结算文件。', settlement, phase == 'post')
    counts = {state: sum(row['status'] == state for row in checks) for state in STATES}
    status = next(state for state in STATES if counts[state])
    if phase == 'closed' and status == 'ok':
        status = 'closed'
    fields = ('order', 'kind', 'at', 'instruction', 'side', 'qty', 'ticks', 'execution')
    events = snapshot.get('events')
    timeline = [{key: event[key] for key in fields if key in event} for event in events if isinstance(event, dict)] if isinstance(events, list) else []
    return dict(mode='simulation', as_of=snapshot['as_of'], day=day, phase=PHASES.get(phase, '未覆盖'),
                status=status, counts=counts, checks=checks, orders=list(book['orders'].values()) if book else [],
                timeline=timeline)


def rehearse(scenario):
    return dict(evaluate(sample(scenario)), scenario=scenario, title=SCENARIOS[scenario])
