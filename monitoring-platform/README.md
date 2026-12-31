# 第三阶段：平台部署与验收

[全部文档](../README.md#文档导航) · [第一阶段：架构设计](docs/ARCHITECTURE.md) · [第二阶段：环境规划](docs/ENVIRONMENT.md) · [下一步：指标与规则](docs/PROMETHEUS.md)

本页以全新 Linux 中心机为例，所有命令均在仓库的 `monitoring-platform/` 目录执行。已有环境升级请先读[发布门禁和恢复说明](docs/OPERATIONS.md)，不要覆盖现有 `.env` 和主机清单。

## 1. 首次启动

```bash
test -f .env || cp .env.example .env
chmod 600 .env
```

编辑 `.env`，至少替换 `GF_ADMIN_PASSWORD`。确认 `prometheus/inventory.json` 中的主机与预期服务、`prometheus/targets/business.json` 中的业务入口符合本次部署范围。首次体验可保留示例目标。

```bash
STRICT_MODE=1 bash deploy/deploy.sh
```

脚本校验编排、检查主机环境与采集清单、拉取镜像并启动服务，最后检查就绪接口和实际指标。演示环境自动生成目标；生产环境须先运行 `bash deploy/monitor.sh inventory` 并审核差异，然后设置 `DEPLOY_ENV=production`，按[发布门禁](docs/RELIABILITY.md)配置真实业务、通知和备份。不要把 `running` 当作验收成功。

## 2. 验收

```bash
docker compose ps
bash deploy/monitor.sh health --all
curl -fsS http://127.0.0.1:5001/heartbeat
```

| 检查项 | 通过标准 | 不通过时先看 |
| --- | --- | --- |
| 服务和目标 | 11 个服务运行，`health --all` 返回 0 | `docker compose logs --tail=100 服务名`，再查 Prometheus 的 Targets |
| 值班台 | `curl -f http://127.0.0.1:8090/health` 成功并能用授权账号登录 | 核对通知状态卷、Grafana 组织和账号角色 |
| 告警心跳 | `/heartbeat` 返回 200 | 首次启动等下一轮 Watchdog；持续 503 时查 Prometheus、Alertmanager 和网关 |
| 业务入口 | Prometheus 查询 `probe_success{job="business-http"}`，每个预期入口为 1 | 对照 `probe_http_status_code`、模块正则和 DNS |
| 日志链路 | `time() - log_canary_last_success_seconds` 返回 nginx、docker 两路，均不超过 120 秒 | 分别检查文件挂载、Docker 服务发现和 Loki 写入 |
| 看板 | Grafana 的 Monitoring 文件夹显示 [5 张看板](docs/GRAFANA_DASHBOARDS.md) | 检查 Grafana 启动日志和数据源 |

首次启动可能还没有昨日统计或成功备份。运行 `bash deploy/monitor.sh inspect` 后打开 `reports/` 下的 HTML，区分“未知”和“异常”。[日报退出码说明](docs/INSPECTION.md)

## 3. 服务入口

下表为中心机本地入口，默认全部绑定 `127.0.0.1`。远端使用隧道或受控反向代理，见[网络规划](docs/ENVIRONMENT.md)。

| 服务 | 端口与路径 | 用途 |
| --- | --- | --- |
| Grafana | `3000/` | 查看指标与日志，账号见 `.env` |
| Prometheus | `9090/targets` | 采集目标、查询与告警规则 |
| Alertmanager | `9093/` | 活动告警与静默 |
| Node Exporter | `9100/metrics` | 主机及清单指标 |
| cAdvisor | `8080/metrics` | 容器指标 |
| Loki | `3100/ready` | 日志存储就绪状态 |
| Alloy | `9080/-/ready` | 日志采集器就绪；写入还要看心跳 |
| 值班台 | `8090/` | [事件、资产、报告与审计](docs/DESK.md) · [只读交易演练](docs/TRADING.md) |
| 示例 Nginx | `8081/` | 默认业务探测和文件日志来源 |
| 通知网关 | `127.0.0.1:5001/heartbeat` | Watchdog 链路，非企业通知送达凭证 |
| Blackbox Exporter | `127.0.0.1:9115/metrics` | HTTP/HTTPS 探测器自身指标 |

### 验收交易演练（可选）

登录值班台，打开「交易演练」，选择「对账 · 持仓差异」（`position_break`）。预期报告为 **P0**：内部持仓为 8，模拟柜台持仓为 10。切换到「标准日巡检」后，应看到独立正常样例的 6 个时段，不包含刚才的故障。

从旧版升级时，请同步更新 `webhook/`、`trading/` 和 `docker-compose.yml`，并重建 `ops-console`，确认 `/platform/trading` 以只读方式挂载。演练通过不代表实盘系统可用。详见[交易演练手册](docs/TRADING.md)。

## 4. 配置变更与数据保留

```bash
docker compose config -q
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml
```

- 修改主机、业务或中间件目标后执行 `bash deploy/monitor.sh inventory` 并审核基线变化，等待文件发现刷新。主配置和规则需校验后重载，例如 `curl -fsS -X POST http://127.0.0.1:9090/-/reload`。核对 Targets 和 Rules，不要只检查命令退出码。
- 默认指标保留 15 天、日志保留 14 天。`prometheus-data`、`loki-data`、`grafana-data` 保存历史和界面数据；`alertmanager-data`、`notification-state`、`promtail-positions` 分别保存告警状态、值班事件和采集位置。
- `docker compose down` 保留命名卷，添加 `-v` 会删除卷。`bash deploy/backup.sh` 只备份配置和运行代码。上线前按[运维手册](docs/OPERATIONS.md)单独安排数据卷备份和恢复演练。
