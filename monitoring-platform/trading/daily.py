from datetime import date

from .engine import STATES, check_profile, evaluate
from .schedule import PHASES, ROOT, instant, read_json, session, validate_calendar


def daily(day, snapshots, profile=None, windows=None):
    if date.fromisoformat(day).isoformat() != day or not isinstance(snapshots, list):
        raise ValueError('整日回放需要 YYYY-MM-DD 交易日与快照数组')
    profile = read_json(ROOT / 'profile.json') if profile is None else profile
    windows = read_json(ROOT / 'calendar.json') if windows is None else windows
    check_profile(profile)
    periods = {window['start']: dict(phase=PHASES[window['phase']], start=window['start'], end=window['end'],
                                    samples=0, status='unknown', issues=[])
               for start, end, window in validate_calendar(windows) if window['day'] == day}
    previous, history, opening = None, [], None
    for snapshot in snapshots:
        stamp = instant(snapshot['as_of'])
        window = session(windows, stamp)
        if not window or window['day'] != day or (previous and stamp <= previous):
            raise ValueError('快照必须属于指定交易日且时间严格递增')
        previous = stamp
        result = evaluate(snapshot, profile, windows)
        period = periods[window['start']]
        issues = [dict(row, at=snapshot['as_of']) for row in result['checks'] if row['action']]
        current = result['status']
        if isinstance(snapshot.get('events'), list):
            events = snapshot['events']
            if events[:len(history)] != history:
                issues.append(dict(key='continuity', status='p0', at=snapshot['as_of'], title='累计事件流',
                                   detail='已观测的交易日委托或成交被更改或遗失', action='核对前后快照，保留原始回报。'))
                current = 'p0'
            else:
                history = events
        if isinstance(snapshot.get('local'), dict) and type(snapshot['local'].get('opening')) is int:
            if opening is None:
                opening = snapshot['local']['opening']
            elif snapshot['local']['opening'] != opening:
                issues.append(dict(key='opening', status='p0', at=snapshot['as_of'], title='期初持仓',
                                   detail='同一交易日的期初持仓发生变化', action='核查前一交易日结转结果。'))
                current = 'p0'
        period['issues'].extend(issues)
        if not period['samples'] or STATES.index(current) < STATES.index(period['status']):
            period['status'] = current
        period['samples'] += 1
    status = min((item['status'] for item in periods.values()), key=STATES.index, default='unknown')
    return dict(mode='simulation', day=day, status=status, periods=list(periods.values()),
                covered=sum(bool(item['samples']) for item in periods.values()), expected=len(periods))
