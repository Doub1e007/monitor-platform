import json
import re
from datetime import datetime


def schedule(raw, routes=None):
    shifts = json.loads(raw or '[]')
    if not isinstance(shifts, list):
        raise ValueError('值班表必须为数组')
    result = []
    for item in shifts:
        if not isinstance(item, dict) or set(item) != {'team', 'name', 'route', 'start', 'end'}:
            raise ValueError('值班信息字段不完整')
        if not all(isinstance(value, str) and 1 <= len(value.strip()) <= 80 for value in item.values()):
            raise ValueError('值班字段不能为空或过长')
        if not re.fullmatch(r'[A-Za-z0-9._/-]+', item['route']) or item['route'] == 'escalation' or (routes is not None and item['route'] not in routes):
            raise ValueError('值班渠道无效')
        shift = dict(item)
        for field in ('start', 'end'):
            stamp = datetime.fromisoformat(item[field].replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                raise ValueError('值班时间必须带时区')
            shift[field] = stamp.timestamp()
        if shift['start'] >= shift['end'] or any(
                previous['team'] == shift['team'] and previous['end'] > shift['start'] and previous['start'] < shift['end']
                for previous in result):
            raise ValueError('值班时间无效或同一团队班次重叠')
        result.append(shift)
    return sorted(result, key=lambda shift: shift['start'])
