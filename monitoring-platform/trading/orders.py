from datetime import timedelta

from .schedule import instant


MILLISECOND = timedelta(milliseconds=1)
TERMINAL = {'filled', 'canceled', 'rejected'}


class Conflict(ValueError):
    pass


def number(value, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError('数量或时间阈值不是有效整数')
    return value


def identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        raise ValueError('标识为空或过长')
    return value


def age(now, value):
    delta = now - instant(value)
    if delta.total_seconds() < 0:
        raise ValueError('观测时间在回放时刻之后')
    return delta // MILLISECOND


def review(events, now, limits, closing=False):
    if not isinstance(events, list):
        raise ValueError('缺少订单事件流')
    orders, fills, instructions = {}, {}, set()
    repeats = 0
    for event in events:
        key = identifier(event['order'])
        kind = event['kind']
        stamp = instant(event['at'])
        if stamp > now:
            raise Conflict('事件时间晚于回放时刻')
        if kind == 'sent':
            instruction = identifier(event['instruction'])
            if key in orders or instruction in instructions:
                raise Conflict('重复订单或重复交易指令')
            if event['side'] not in ('buy', 'sell'):
                raise Conflict('委托方向无效')
            orders[key] = dict(order=key, side=event['side'], qty=number(event['qty'], 1), filled=0,
                               state='sent', since=event['at'], last=stamp)
            instructions.add(instruction)
            continue
        if key not in orders:
            raise Conflict('回报没有对应的本地委托')
        order = orders[key]
        state = order['state']
        if kind == 'fill':
            execution = identifier(event['execution'])
            fill = dict(order=key, qty=number(event['qty'], 1), ticks=number(event['ticks'], 1))
            if execution in fills:
                if fills[execution] != fill:
                    raise Conflict('同一成交编号的回报内容不一致')
                repeats += 1
                continue
        if stamp < order['last'] or state in TERMINAL:
            raise Conflict('回报乱序或终态后出现新回报')
        order['last'] = stamp
        if kind == 'accepted' and state == 'sent':
            order['state'] = 'accepted'
        elif kind == 'rejected' and state == 'sent':
            order['state'] = 'rejected'
        elif kind == 'cancel_requested' and state in ('accepted', 'partial'):
            order.update(state='cancel_pending', since=event['at'])
        elif kind == 'cancel_rejected' and state == 'cancel_pending':
            order['state'] = 'partial' if order['filled'] else 'accepted'
        elif kind == 'canceled' and state == 'cancel_pending':
            order['state'] = 'canceled'
        elif kind == 'fill' and state in ('accepted', 'partial', 'cancel_pending'):
            order['filled'] += fill['qty']
            if order['filled'] > order['qty']:
                raise Conflict('累计成交数量超过委托数量')
            fills[execution] = fill
            if order['filled'] == order['qty']:
                order['state'] = 'filled'
            elif state != 'cancel_pending':
                order['state'] = 'partial'
        else:
            raise Conflict('非法订单状态转换或未知回报')
    pending, net = [], 0
    for order in orders.values():
        state = order['state']
        elapsed = age(now, order.pop('since'))
        order.pop('last')
        if state == 'sent' and elapsed >= limits['ack_ms']:
            pending.append('委托确认超时，状态未知')
        elif state == 'cancel_pending' and elapsed >= limits['cancel_ms']:
            pending.append('撤单超时，不能认定已撤销')
        elif closing and state not in TERMINAL:
            pending.append('盘后仍有未完结委托')
        net += order['filled'] if order['side'] == 'buy' else -order['filled']
    return dict(orders=orders, fills=fills, repeats=repeats, net=net, pending=pending)


def external_index(rows, field, attributes):
    if not isinstance(rows, list):
        raise ValueError('外部账本不完整')
    result = {}
    for row in rows:
        key = identifier(row[field])
        if key in result:
            raise Conflict('柜台快照含重复记录')
        result[key] = {name: number(row[name], 0) if name in ('qty', 'filled', 'ticks') else identifier(row[name])
                       for name in attributes}
    return result
