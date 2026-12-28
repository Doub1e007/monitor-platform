# 第八阶段：Python 自动化巡检与每日运维报告

[全部文档](../../README.md#文档导航) · [上一步：告警通知](ALERTMANAGER.md) · [上线与故障处置](OPERATIONS.md)

巡检脚本从 Prometheus、Loki、Alertmanager、主机清单和配置备份读取数据，生成一份 HTML 报告及同内容 JSON 快照。报告分成当前状态和前一自然日统计：跨日执行时，统计窗口固定为昨天 00:00:00 到今天 00:00:00，不受执行时刻影响。

## 手动执行

在 `monitoring-platform` 目录执行：

```bash
bash deploy/monitor.sh inspect
```

默认结果写入 `reports/daily-YYYY-MM-DD.html` 和 `.json`，该目录已加入忽略列表。可以单独指定输出目录：

```bash
python3 -B inspection/main.py --output /var/lib/monitoring/reports
```

报告检查：

- **异常**：已有数据明确表示存在问题；
- **未知**：接口不可达、目标缺失或没有有效样本，不能当作正常；
- **统计**：昨日或当前的数量统计，不代表告警；
- CPU 为最近 5 分钟平均，磁盘按挂载点取最高值；
- 容器服务按 `inventory.json` 的预期服务名判断，副本数不参与健康结论；
- 日志查询依赖 Loki 标签和 Nginx JSON 日志格式；
- 业务探测展示当前状态、昨日采样可用率、覆盖率、未知时长、估算故障时长和最长连续失败。每 15 秒预期一次；普通自然日共 5760 次，按实际自然日长度处理夏令时。若只收到 4320 条且全部成功，则采样可用率 100%、覆盖率 75%、未知 6 小时，不能判定 99.9% 达标；
- 日志来源分别检查 Nginx 与 Docker 心跳；通知网关处于演示模式会提示异常；
- 本地备份检查最近 26 小时内的压缩包及必要文件；启用异地备份后另查远端同步状态和上次成功时间。

## 通知

巡检发送 `{"text":"摘要"}`，要求网关成功时返回 HTTP 2xx。以下示例使用本机网关，须先按[值班配置](OPERATIONS.md)启用生产通知，否则演示模式会返回 503。不要把真实渠道地址写入仓库：

```bash
export INSPECTION_WEBHOOK_URL=http://127.0.0.1:5001/report
bash deploy/monitor.sh inspect --notify
```

报告先落盘，再发送通知。通知失败不会删除已生成的报告，但命令返回非零，方便 Cron 或 systemd 发现失败。建议通知摘要只放异常前 8 项和昨日统计，完整内容从 HTML 报告查看。

## 定时运行

示例配置见 `inspection/daily.cron`，建议由独立的运维用户执行：

```cron
0 9 * * * cd /opt/monitoring-platform && . /etc/monitoring/inspection.env && bash deploy/monitor.sh inspect --notify >> logs/inspection-cron.log 2>&1
```

将路径替换为实际安装目录，先手动运行一次创建日志目录，再将任务加入运行用户的 `crontab -e`。按服务器本地时区执行。环境文件使用 `export` 导出 `INSPECTION_WEBHOOK_URL`，按需覆盖 `PROMETHEUS_URL`、`LOKI_URL`、`ALERTMANAGER_URL`（默认本机 9090、3100、9093）及 `BACKUP_DIR`。限制文件读取权限。未配置通知时直接使用 `daily.cron` 中的本地归档命令。Shell 入口使用锁，同日重跑覆盖当天报告；重复使用 `--notify` 会再次推送。

昨日告警按曾处于 firing 的标签组合计数，不是故障次数或恢复数；容器启动时间变化不包括所有重建。日志统计只覆盖已接入的日志流，不代表每台远端主机。异地备份状态来自备份任务上报的指标，巡检不会重新下载或恢复远程文件。需要 Python 3.8+，无第三方依赖。

## 退出码

| 退出码 | 含义 |
|---:|---|
| `0` | 检查完成，未发现未知数据；默认模式允许已知异常，便于日报发送 |
| `1` | `--strict` 模式发现异常，或保留给严格流水线使用 |
| `2` | 存在未知数据、接口不可用、配置缺失或通知失败 |

每日发送建议使用默认模式，避免服务器短时不可达导致日报根本不发送；生产发布或值班检查可使用 `--strict`。

## 任务监控与周期报告

`prometheus/textfile/inspection.prom` 在执行前后原子更新。`InspectionMissing` 表示无记录或超过 26 小时没运行，`InspectionTimeout` 表示执行超过 15 分钟；`InspectionFailed`、`InspectionNotifyFailed` 和 `InspectionDataIncomplete` 分别检查执行、投递和数据完整性。执行完成不等于所有检查通过，通知未启用的值是 `-1`。任务异常中止不会清除上次成功时间。

```bash
bash deploy/monitor.sh report weekly
bash deploy/monitor.sh report monthly --as-of 2026-12-01
```

按照服务器日历汇总前一个完整自然周（周一开始）或月。示例月报统计 2026 年 11 月，读取 11 月 2 日到 12 月 1 日生成的日报，以 `day` 复核统计日期。输出以周期起始日命名的 HTML、JSON；可加 `--notify`。缺失、损坏和采样不足都会显式提示，退出码 2。可用率按样本总量加权，不平均各天百分比。容量趋势只比较同一主机、指标、挂载点的巡检快照，不能代替全天峰值。设置 `inspection/daily.cron` 前请确认工作目录和时区，至少保留 32 天日报。若更改抓取间隔，同步修改统计、告警和看板中的 15 秒假设。

## 本地测试

```bash
python3 -B -m unittest discover -s inspection -b
```

测试使用模拟数据，不会调用生产接口。真实部署验收应验证：Prometheus、Loki、Alertmanager 关闭时报告为未知；恢复后报告重新能获取数据；两台服务器存在同名服务时可以按主机分别显示；通知网关失败时报告仍保留。
