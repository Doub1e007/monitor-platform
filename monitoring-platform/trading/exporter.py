from http.server import BaseHTTPRequestHandler, HTTPServer
import os

from .engine import rehearse


def metrics(report):
    lines = [f'trading_sim_check{{check="{row["key"]}",result="{row["status"]}"}} 1'
             for row in report['checks']]
    return '\n'.join(lines) + '\n'


class Collector(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/metrics':
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; version=0.0.4')
        self.send_header('Content-Length', str(len(self.server.payload)))
        self.end_headers()
        self.wfile.write(self.server.payload)


if __name__ == '__main__':
    report = rehearse(os.environ.get('SIM_SCENARIO', 'healthy'))
    with HTTPServer(('0.0.0.0', 9129), Collector) as server:
        server.payload = metrics(report).encode()
        server.serve_forever()
