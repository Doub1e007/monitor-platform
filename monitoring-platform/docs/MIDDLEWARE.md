# 数据库、中间件与 JVM 指标

Prometheus 读取 `prometheus/targets/middleware/*.json`，默认 `services.json` 为 `[]`，不访问任何数据库。请在业务侧部署已有的指标导出器或启用应用指标端点，数据库授权由业务侧管理。只允许中心机访问指标端口，不要把数据库连接串、用户或密码写入清单。

```json
[
  {"targets":["db-exporter.internal:9104"],"labels":{"engine":"mysql","service":"orders-db","env":"prod","project":"shop","team":"data"}},
  {"targets":["redis-exporter.internal:9121"],"labels":{"engine":"redis","service":"cache","env":"prod","project":"shop","team":"data"}},
  {"targets":["app.internal:8088"],"labels":{"engine":"jvm","service":"order-api","env":"prod","project":"shop","team":"api","metrics_path":"/actuator/prometheus","depends_on":"orders-db,cache"}}
]
```

一个地址只能出现一次，端点为 `主机名或 IPv4:端口`。默认 HTTP `/metrics`，`metrics_path` 必须是绝对路径。若需 TLS 或独立认证，在受控内网代理或单独的 Prometheus 抓取任务配置，不能只改这个 JSON。`depends_on` 仅指向同环境、同项目已经登记的服务。

| engine | 关键指标 | 告警口径 |
| --- | --- | --- |
| mysql | `mysql_up`、`mysql_global_status_threads_connected`、`mysql_global_variables_max_connections` | 连接占用超过 85% 持续 5 分钟 |
| postgres | `pg_up`、`pg_stat_database_numbackends`、`pg_settings_max_connections` | 数据库连接汇总超过上限的 85% 持续 5 分钟 |
| redis | `redis_up`、`redis_memory_used_bytes`、`redis_memory_max_bytes` | 有明确上限时超过 90% 持续 5 分钟 |
| nginx | `nginx_up`、`nginx_connections_accepted`、`nginx_connections_handled` | 5 分钟接入与处理增量差大于 1，持续 2 分钟 |
| jvm | `jvm_memory_used_bytes`、`jvm_memory_max_bytes`，`area="heap"` | 按实例汇总，堆使用超过 90% 持续 5 分钟 |
| rabbitmq | `rabbitmq_queue_messages_ready` | 待处理消息超过 10000 持续 10 分钟 |
| kafka | `kafka_consumergroup_lag` | 消费滞后超过 10000 持续 10 分钟 |

执行 `bash deploy/monitor.sh inventory`，复核预期指标后运行 `bash deploy/monitor.sh inventory --check`。等待文件发现刷新，先看 `up{job="middleware"}`，再确认表中指标、单位和标签是否符合实际导出器版本。`MiddlewareTargetMissing` 检查预期目标是否消失；`MiddlewareUnavailable` 检查抓取和服务存活；`MiddlewareMetricsMissing` 检查在线但缺少基础指标的情况。RabbitMQ/Kafka 只检查对应指标族，不能代替队列级或消费组级的额外核对。阈值是起点，调整后用 `promtool test rules` 验证触发和恢复。
