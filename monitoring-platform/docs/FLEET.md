# 主机接入与平台自监控

以下命令从 `monitoring-platform` 执行。中心机需要 Linux、Docker Compose v2、Python 3.8+（仅标准库）。远端默认只传指标。接入[日志扩展](LOGGING.md)并确认心跳后，在相应主机加 `"logs":true`。也可从[值班台](DESK.md)导出清单变更申请。

## 1. 接入被监控机

把 `agent/docker-compose.yml` 复制到远端 Linux 的独立目录，在该目录执行：

```bash
export AGENT_IP=192.168.10.12
docker compose config -q
docker compose up -d
docker compose ps
```

改成该机的内网 IPv4，后续执行 Compose 也要提供此变量，可保存在远端同目录 `.env`。仅主机监控用 `docker compose up -d node-exporter`。仅允许中心机访问 TCP 9100 和 8080，不向公网发布。cAdvisor 使用特权、宿主机挂载和 `/dev/kmsg`，只在受信任的 Linux Docker 主机部署。中心机已有采集器，不重复安装。

## 2. 维护中心清单

在 `prometheus/inventory.json` 数组中保留中心机，追加对象（下列地址仅作示例）：

```json
{
  "hostname": "prod-web-02", "env": "prod", "project": "mall",
  "team": "operations", "region": "east", "role": "web",
  "node": "192.168.10.12:9100", "cadvisor": "192.168.10.12:8080",
  "services": ["nginx", "order-api"]
}
```

`hostname` 全局唯一，采集地址不可重复。仅主机监控省略 `cadvisor` 和 `services`。按 Compose 服务名匹配，非 Compose 容器回退到容器名。同一主机同名服务只判断是否至少有一个实例，不校验副本数。中心示例 nginx 还承担文件日志心跳，替换时需同时调整业务依赖、清单和网关日志探针。

```bash
python3 deploy/inventory.py
python3 deploy/inventory.py --check
docker compose config -q
bash deploy/monitor.sh health --all
```

首次从旧版升级：先备份原有自定义 `targets/*/hosts.yml`，将主机迁入清单后移除旧文件中重复的地址。旧 `*.yml` 仍可采集，但不自动加入预期服务检查。先核对[版本迁移](LOGGING.md)与[发布流程](RELIABILITY.md)。后续增删主机只运行 `python3 deploy/inventory.py` 或 `bash deploy/monitor.sh inventory`，无需重启；生产部署只检查结果。下线时先复核服务依赖，审批、同步并确认目标消失后再停止远端采集器。

`targets/{node,cadvisor}/managed.json` 与 `textfile/inventory.prom` 是生成物，不手改。先校验完整清单再按文件替换；同步失败后修复并重跑 `--check`。中心 Node Exporter 的 textfile 由独立 `inventory` 任务读取，避免远端标签被中心机标签覆盖。该任务不可用时预期比对暂停，由 `InventoryUnavailable` 告警。

## 3. 独立心跳值守

Prometheus 的 `Watchdog` 持续触发，Alertmanager 每分钟向接收器投递。`GET /heartbeat` 未收到或超过 180 秒没有新心跳返回 503，正常返回 200。接收器重启后需等待新心跳。`HeartbeatMissing` 另有 3 分钟持续确认时间。Prometheus 停止后，Alertmanager 在已有告警到期前仍可能重发，实际发现时间可能超过 3 分钟。

**必须在另一台独立机器上部署外部检查才能发现整机停机**。需要 Bash、curl、flock、grep 和独立通知网关（接收 JSON `alertname`、`status`，成功返回 2xx）。不要把通知发回本平台的演示接收器。将 `agent/check-heartbeat.sh` 放到该机，私有环境文件配置：

```bash
export HEARTBEAT_URL=https://monitor.example.invalid/heartbeat
export NOTIFY_URL=https://notify.example.com/monitoring
```

替换示例地址，限制环境文件权限，使用独立值班通道。仅向探测机开放心跳读取，心跳写入应限制在平台内部。先手动运行，再配置该机用户的 crontab：

```cron
* * * * * . /etc/monitor-heartbeat.env && bash /opt/monitor/check-heartbeat.sh
```

默认连续两次失败才发 `firing`（`HEARTBEAT_FAILURES` 可调），恢复发 `resolved`。脚本要求 Python 3，按 JSON 字段判断状态，区分超时、网络、过期、HTTP 和响应格式问题。通知只在收到 2xx 后更新状态，失败下次重试。异常期间返回非零；状态在 `$HOME/.monitor-heartbeat`，多套平台分别设置 `STATE_DIR`。整机停机仍需监测业务入口时，使用[独立观测栈](RELIABILITY.md)。

## 4. 验收与排障

1. 等待约一分钟，查看 Grafana「监控平台健康与主机接入」及 Docker 看板的采集主机筛选。查询 `up{job=~"node-exporter|cadvisor|inventory|platform"}` 和 `inventory_service_expected` 核对主机和预期服务。
2. 在测试环境停止两台机器中一台的同名服务，另有具名容器正常时应只收到该机 `ContainerDown`。最后一个具名容器消失则报 `CadvisorMetricsMissing`。采集端不可达报 `CadvisorDown`；目标从发现列表丢失报 `InventoryTargetMissing`。
3. 查看 `curl -i http://127.0.0.1:5001/heartbeat`。在测试环境暂停 Alertmanager 超过 3 分钟，确认外部通知；恢复后确认收到恢复消息。平台状态面板表示指标可抓取，不等同业务可用。
4. 本地回归（需对应版本 promtool、amtool、alertmanager，心跳测试占用回环端口 19193）：

```bash
promtool check rules prometheus/rules/*.yml
promtool test rules prometheus/rules/tests/container_alerts_test.yml
amtool check-config alertmanager/alertmanager.yml
python3 -B webhook/test_heartbeat.py
```
