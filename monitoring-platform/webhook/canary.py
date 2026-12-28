import json
import re
import time
import uuid
from http.client import HTTPException
from urllib.parse import urlencode
from urllib.request import urlopen


class Canary:
    def __init__(self, nginx='http://nginx', loki='http://loki:3100'):
        self.nginx = nginx
        self.loki = loki
        self.last = {'nginx': 0, 'docker': 0}
        self.failures = dict(self.last)
        self.remote = set()

    def emit(self):
        marker = 'monitor-canary-' + uuid.uuid4().hex
        print(marker, flush=True)
        try:
            with urlopen(self.nginx + '/?' + marker, timeout=3):
                pass
        except (OSError, HTTPException):
            pass
        return marker

    def check(self, marker):
        for source, selector in [('nginx', '{job="nginx",logtype="access"}'), ('docker', '{job="docker",compose_service="webhook-receiver"}')]:
            params = urlencode({'query': f'{selector} |= "{marker}"', 'limit': 1, 'start': time.time_ns() - 120_000_000_000})
            try:
                with urlopen(self.loki + '/loki/api/v1/query_range?' + params, timeout=5) as response:
                    data = json.load(response)
                if data['status'] == 'success' and data['data']['result']:
                    self.last[source] = int(time.time())
                    continue
            except (HTTPException, OSError, ValueError, KeyError, TypeError):
                pass
            self.failures[source] += 1

    def run(self):
        while True:
            marker = self.emit()
            time.sleep(30)
            self.check(marker)
            self.remote = self.active_agents()

    def active_agents(self):
        query = 'sum by (hostname) (count_over_time({job="docker",compose_service="log-heartbeat"} |= "monitor-canary-agent" [90s]))'
        try:
            with urlopen(self.loki + '/loki/api/v1/query?' + urlencode({'query': query}), timeout=5) as response:
                data = json.load(response)
            return {row['metric']['hostname'] for row in data['data']['result']
                    if float(row['value'][1]) > 0 and re.fullmatch('[a-zA-Z0-9_.-]+', row['metric'].get('hostname', ''))}
        except (HTTPException, OSError, ValueError, KeyError, TypeError, IndexError):
            return set()

    def metrics(self):
        for name in sorted(self.remote):
            yield f'log_agent_recent{{hostname="{name}"}} 1'
        for source, last in self.last.items():
            yield f'log_canary_last_success_seconds{{source="{source}"}} {last}'
            yield f'log_canary_failures_total{{source="{source}"}} {self.failures[source]}'
