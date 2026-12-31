import json
from datetime import date, datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PHASES = {'pre': '盘前', 'live': '盘中', 'night': '夜盘', 'pause': '休市间隔', 'post': '盘后', 'closed': '休市'}


def read_json(path):
    with path.open('rb') as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError('回放文件不能超过 4 MiB')
    return json.loads(raw.decode('utf8'))


def instant(value):
    if not isinstance(value, str):
        raise ValueError('时间必须是带时区的 ISO 8601 字符串')
    stamp = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    if stamp.tzinfo is None:
        raise ValueError('时间缺少时区')
    return stamp


def validate_calendar(windows):
    if not isinstance(windows, list):
        raise ValueError('交易日历必须是时间窗列表')
    previous = None
    periods = []
    for window in windows:
        start, end = instant(window['start']), instant(window['end'])
        phase, day = window['phase'], window['day']
        if phase not in PHASES or start >= end or (previous and start < previous):
            raise ValueError('日历含无效阶段、重叠或乱序时间窗')
        if (phase == 'closed' and day is not None) or (phase != 'closed' and date.fromisoformat(day).isoformat() != day):
            raise ValueError('交易日格式错误，休市日请使用 null')
        periods.append((start, end, window))
        previous = end
    return periods


def session(windows, now):
    return next((window for start, end, window in validate_calendar(windows) if start <= now < end), None)
