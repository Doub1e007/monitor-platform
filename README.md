# Docker 服务器监控与日志分析平台

用 Docker Compose 在 Linux 中心机集中查看主机、容器、中间件、网站可用性与多机日志。值班人员可以在同一工作台接手告警、记录处置、查看采集资产和巡检报告。独立观测节点可在中心机失联时继续探测业务。

**第一次使用？** 先看[架构设计](monitoring-platform/docs/ARCHITECTURE.md)和[环境规划](monitoring-platform/docs/ENVIRONMENT.md)，再按[部署与验收](monitoring-platform/README.md)启动。已有平台的值班人员可直接查看[故障处置手册](monitoring-platform/docs/OPERATIONS.md)。

## 快速开始

**只想试用[量化交易运维演练](monitoring-platform/docs/TRADING.md)？** 无需部署平台，在 `monitoring-platform/` 下用 Python 3.8+ 运行 `python3 -B -m trading --list` 即可查看场景。演练只回放模拟数据，不连接券商，不执行交易。

在已安装 Docker Engine、Compose v2、Bash 和 Python 3.8+ 的 Linux 主机上，从仓库根目录执行：

```bash
cd monitoring-platform
test -f .env || cp .env.example .env
```

首次启动前先编辑 `.env`，设置独立的 `GF_ADMIN_PASSWORD`，确认[端口和网络](monitoring-platform/docs/ENVIRONMENT.md)不会与现有服务冲突。以下命令用于全新安装：

```bash
STRICT_MODE=1 bash deploy/deploy.sh
docker compose ps
bash deploy/monitor.sh health --all
```

中心机本地打开 `http://127.0.0.1:8090` 进入值班台，`http://127.0.0.1:3000` 进入 Grafana 的 **Dashboards → Monitoring**。两者使用 Grafana 账号。远程访问请使用 SSH 隧道或受控 HTTPS 代理，不要将监控端口直接开放到公网。

> 默认只探测示例 Nginx，通知为演示模式，异地备份未启用。看到绿色看板并不代表真实网站可用或值班人员已收到通知。上线前请完成[生产配置与演练](monitoring-platform/docs/OPERATIONS.md)。

## 文档导航

阶段编号表示建议阅读顺序。第一、二阶段先确定监控范围和部署条件，第三阶段才开始启动容器。

| 阶段 | 文档 | 完成后应能回答的问题 |
| --- | --- | --- |
| 第一阶段 | [需求分析与架构设计](monitoring-platform/docs/ARCHITECTURE.md) | 哪些服务要监控？哪些故障需要独立探测？ |
| 第二阶段 | [环境规划与部署前检查](monitoring-platform/docs/ENVIRONMENT.md) | 中心机、网络、磁盘和权限是否就绪？ |
| 第三阶段 | [平台部署与验收](monitoring-platform/README.md) | 如何启动 11 个服务并验证实际采集？ |
| 第四阶段 | [Prometheus 指标与规则](monitoring-platform/docs/PROMETHEUS.md) · [多机接入与自监控](monitoring-platform/docs/FLEET.md) | 主机、容器和平台自身的指标是否齐全？ |
| 第五阶段 | [Grafana 看板](monitoring-platform/docs/GRAFANA_DASHBOARDS.md) | 如何从总览定位到主机、容器或业务入口？ |
| 第六阶段 | [日志采集](monitoring-platform/docs/LOGGING.md) · [Loki 查询](monitoring-platform/docs/LOKI.md) | 如何区分没有流量和采集中断？ |
| 第七阶段 | [告警通知与处置](monitoring-platform/docs/ALERTMANAGER.md) | 谁接收、确认和升级告警？ |
| 第八阶段 | [Python 巡检与每日运维报告](monitoring-platform/docs/INSPECTION.md) | 如何定时汇总昨天的数据与当前异常？ |
| 第九阶段 | [值班台与变更审核](monitoring-platform/docs/DESK.md) | 谁在处理？怎样交接、静默、变更或下线目标？ |
| 第十阶段 | [可靠发布与灾备](monitoring-platform/docs/RELIABILITY.md) | 发布失败如何退回？整机中断后如何继续告警和恢复？ |
| 第十一阶段 | [量化交易运维演练](monitoring-platform/docs/TRADING.md) | 如何离线回放夜盘、行情断流、未知委托、持仓差异和整日巡检？ |

## 常用任务

| 我要做什么 | 从哪里开始 |
| --- | --- |
| 不接实盘，先做交易故障演练 | 在 `monitoring-platform/` 运行 `python3 -B -m trading --scenario position_break`，或登录值班台 → 交易演练 |
| 新接入一台 Linux 主机 | [采集端部署及资产清单](monitoring-platform/docs/FLEET.md) |
| 添加网站、配置值班渠道或恢复备份 | [上线与故障处置](monitoring-platform/docs/OPERATIONS.md) |
| 启停服务、查看日志、手动巡检 | [运维脚本参考](monitoring-platform/deploy/README.md) |
| 接入远端日志、数据库和 JVM | [日志采集与迁移](monitoring-platform/docs/LOGGING.md) · [中间件目标](monitoring-platform/docs/MIDDLEWARE.md) |
| 查看哪些场景做过实测、如何复测 | [本轮验证](monitoring-platform/docs/VALIDATION.md) · [历史 P0 复测](monitoring-platform/docs/P0-RETEST.md) |

## 使用边界

默认仍是单中心。独立探测不等于数据服务自动切换；远端日志、真实通知、异地复制和定时任务都需要显式配置。已有环境先看[Promtail 迁移](monitoring-platform/docs/LOGGING.md)和[离线快照](monitoring-platform/docs/RELIABILITY.md)，不要直接用新版本覆盖旧目录。
