#!/usr/bin/env python3
"""Alertmanager Webhook 接收器（示例通知网关）

用途：
  Alertmanager 触发告警后，按 alertmanager.yml 中 webhook_configs 的 URL
  将告警 JSON POST 到本服务；本服务把通知摘要逐条打印到标准输出（JSON 行），
  Docker 日志被 Promtail 的 docker_sd 自动采集进 Loki，可查询
  {container="webhook-receiver"} 形成"告警 → 通知 → 可检索"闭环。

说明：
  生产环境请将本示例接收器替换为钉钉/企业微信/飞书机器人或真实通知网关，
  只需修改 alertmanager.yml 中各 receiver 的 webhook URL 即可，路由/分组/
  抑制逻辑无需变更。
"""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 5001
last_heartbeat = 0


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 (标准库方法名)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception as exc:
            print(json.dumps({"ts": _now(), "path": self.path, "error": str(exc)},
                             ensure_ascii=False), flush=True)
            self._reply(400)
            return

        receiver = payload.get("receiver", "-")
        status = payload.get("status", "unknown")
        alerts = payload.get("alerts", [])
        if self.path == "/heartbeat":
            global last_heartbeat
            if receiver != "heartbeat" or not any(
                alert.get("labels", {}).get("alertname") == "Watchdog" and alert.get("status") == "firing"
                for alert in alerts
            ):
                self._reply(400)
                return
            last_heartbeat = time.time()
            self._reply(200)
            return
        if alerts:
            for alert in alerts:
                labels = alert.get("labels", {})
                annotations = alert.get("annotations", {})
                print(json.dumps({
                    "ts": _now(),
                    "path": self.path,
                    "receiver": receiver,
                    "status": alert.get("status", status),
                    "alertname": labels.get("alertname"),
                    "severity": labels.get("severity"),
                    "hostname": labels.get("hostname"),
                    "team": labels.get("team"),
                    "env": labels.get("env"),
                    "container": labels.get("container") or labels.get("instance"),
                    "summary": annotations.get("summary", ""),
                    "description": annotations.get("description", ""),
                }, ensure_ascii=False), flush=True)
        else:
            print(json.dumps({"ts": _now(), "path": self.path, "receiver": receiver,
                              "status": status}, ensure_ascii=False), flush=True)
        self._reply(200)

    def do_GET(self):  # noqa: N802
        if self.path == "/metrics":
            body = f"webhook_last_heartbeat_timestamp_seconds {last_heartbeat}\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/heartbeat":
            self._reply(200 if time.time() - last_heartbeat < 180 else 503)
            return
        # 健康检查 / 手动验证：GET 直接返回 ok
        self._reply(200)

    def _reply(self, code: int):
        body = b'{"status":"ok"}' if code == 200 else b'{"status":"error"}'
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        # 默认访问日志较噪，关闭；只保留上面 do_POST 打印的结构化通知日志
        pass


if __name__ == "__main__":
    print(f"[webhook-receiver] listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), WebhookHandler).serve_forever()
