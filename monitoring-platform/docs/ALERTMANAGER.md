# 第七阶段：告警通知与处置

[全部文档](../../README.md#文档导航) · [上一步：日志排查](LOKI.md) · [下一步：每日巡检](INSPECTION.md)

Prometheus 判断故障是否持续，Alertmanager 负责分组、抑制和静默，通知网关负责按团队投递、确认与升级。**默认 `demo` 模式只记录告警，不发送企业通知。** 配置生产渠道见[运维手册](OPERATIONS.md)。

## 1. 从规则定位故障

| 规则文件 | 代表告警 | 值班时先查什么 |
| --- | --- | --- |
| [主机](../prometheus/rules/node_alerts.yml) | `HostDown`、`HostDiskSpaceLow` | 实例是否可达；用 `df -h` 核对具体挂载点，检查日志轮转和磁盘增长 |
| [容器](../prometheus/rules/container_alerts.yml) | `ContainerDown` | 该机 cAdvisor 是否正常、清单是否匹配，再查 `docker compose ps -a`、退出原因及容器日志 |
| [平台](../prometheus/rules/platform_alerts.yml) | `HeartbeatMissing`、`NotificationFailed` | Prometheus 是否发现 Alertmanager，网关是否可达，独立心跳是否正常 |
| [业务与运维](../prometheus/rules/operations.yml) | `BusinessUnavailable`、`LogSourceSilent`、`RemoteBackupFailed` | 检查响应内容、分来源日志心跳、异地备份最后成功时间 |
| [中间件](../prometheus/rules/middleware.yml) | `MiddlewareTargetMissing`、`MiddlewareUnavailable`、`MiddlewareMetricsMissing` | 先区分目标被删、采集失败、端点在线但关键指标缺失，再看[具体性能规则](MIDDLEWARE.md) |

例如 `BusinessUnavailable` 需要持续满足条件 1 分钟才触发。`pending` 表示仍在观察，`firing` 表示规则已经触发，二者都不是下游签收证明。规则阈值和持续时间以链接中的实际文件为准。

## 2. 确定谁会收到通知

1. [Alertmanager 配置](../alertmanager/alertmanager.yml)按 `env`、`team`、`alertname`、`hostname`、`instance`、`container` 分组。普通告警首次等待 30 秒，组更新间隔 1 分钟，持续未恢复时每 4 小时重复。Watchdog 单独每分钟发往 `/heartbeat`。
2. `HostDown` 抑制同实例的 warning；磁盘 critical 抑制同实例、同挂载点的低空间预警。计划维护可在 Alertmanager 创建有截止时间的静默，限定标签范围并注明原因。
3. 普通告警发送至 `/alert`。当前班次优先，然后按 `env/team` 精确匹配，例如 `prod/api`；未匹配使用 `default`。渠道、链接与响应格式见[值班配置](OPERATIONS.md)。
4. critical 在主渠道失效时立即改发 `escalation`，正常投递后 10 分钟无人接手也会升级。两路不可用时排队重试，观察 `notification_pending_deliveries` 与 `notification_scheduler_last_run_seconds`。优先通过[值班台](DESK.md)实名接手和记录处置。紧急情况下在中心机 `monitoring-platform/` 下执行以下命令，把 `事件ID` 替换为通知中 `#` 后的值：

```bash
docker compose exec -T webhook-receiver python3 /app/notify.py 事件ID
```

确认只取消待执行的升级，不会静默或关闭告警。处理后确认业务恢复、Prometheus 不再触发，并核对原团队和已升级渠道是否收到 `resolved`。记录发现、确认、恢复时间以及根因。

## 3. 验证链路

在 `monitoring-platform/` 下执行：

```bash
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
curl -fsS http://127.0.0.1:9090/api/v1/alertmanagers
curl -fsS http://127.0.0.1:9093/-/ready
curl -fsS http://127.0.0.1:5001/heartbeat
```

若 Prometheus 已触发但没有收到通知，依次检查活动 Alertmanager 列表、分组等待时间、静默与抑制、网关演示状态 `notification_demo_mode` 和失败计数 `notification_failures_total`。心跳返回 200 只证明内部链路在最近 180 秒内有过心跳。

在隔离环境执行 `python3 -B -m unittest discover -s webhook`，验证本地 HTTP 接收、团队分流、确认、升级与恢复。需要 `alertmanager` 可执行程序，或指定 `ALERTMANAGER_BIN`。实际投产前，用测试渠道分别演练确认和超时升级，不要在生产主机压满 CPU 或停止业务来测试。更多场景见[复测记录](P0-RETEST.md)。
