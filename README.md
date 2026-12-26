# Docker 服务器监控与日志分析平台

用 Docker Compose 在一台 Linux 中心机上部署监控平台，集中查看多台主机和容器的指标、中心机日志以及网站可用性。平台支持按团队发送告警，并生成每日 HTML 和 JSON 巡检报告。

**第一次使用？** 先看[架构设计](monitoring-platform/docs/ARCHITECTURE.md)和[环境规划](monitoring-platform/docs/ENVIRONMENT.md)，再按[部署与验收](monitoring-platform/README.md)启动。已有平台的值班人员可直接查看[故障处置手册](monitoring-platform/docs/OPERATIONS.md)。

## 快速开始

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

打开 `http://<中心机IP>:3000`，使用 `.env` 中的 Grafana 账号登录，进入 **Dashboards → Monitoring**。先查看「监控平台健康与主机接入」，再查看「业务入口可用性」。

> 默认只探测示例 Nginx，通知为演示模式，异地备份未启用。看到绿色看板并不代表真实网站可用或值班人员已收到通知。上线前请完成[生产配置与演练](monitoring-platform/docs/OPERATIONS.md)。

## 文档导航

阶段编号表示建议阅读顺序。第一、二阶段先确定监控范围和部署条件，第三阶段才开始启动容器。

| 阶段 | 文档 | 完成后应能回答的问题 |
| --- | --- | --- |
| 第一阶段 | [需求分析与架构设计](monitoring-platform/docs/ARCHITECTURE.md) | 哪些服务要监控？哪些故障需要独立探测？ |
| 第二阶段 | [环境规划与部署前检查](monitoring-platform/docs/ENVIRONMENT.md) | 中心机、网络、磁盘和权限是否就绪？ |
| 第三阶段 | [平台部署与验收](monitoring-platform/README.md) | 如何启动 10 个服务并验证实际采集？ |
| 第四阶段 | [Prometheus 指标与规则](monitoring-platform/docs/PROMETHEUS.md) · [多机接入与自监控](monitoring-platform/docs/FLEET.md) | 主机、容器和平台自身的指标是否齐全？ |
| 第五阶段 | [Grafana 看板](monitoring-platform/docs/GRAFANA_DASHBOARDS.md) | 如何从总览定位到主机、容器或业务入口？ |
| 第六阶段 | [日志采集](monitoring-platform/docs/LOGGING.md) · [Loki 查询](monitoring-platform/docs/LOKI.md) | 如何区分没有流量和采集中断？ |
| 第七阶段 | [告警通知与处置](monitoring-platform/docs/ALERTMANAGER.md) | 谁接收、确认和升级告警？ |
| 第八阶段 | [Python 巡检与每日运维报告](monitoring-platform/docs/INSPECTION.md) | 如何定时汇总昨天的数据与当前异常？ |

## 常用任务

| 我要做什么 | 从哪里开始 |
| --- | --- |
| 新接入一台 Linux 主机 | [采集端部署及资产清单](monitoring-platform/docs/FLEET.md) |
| 添加网站、配置值班渠道或恢复备份 | [上线与故障处置](monitoring-platform/docs/OPERATIONS.md) |
| 启停服务、查看日志、手动巡检 | [运维脚本参考](monitoring-platform/deploy/README.md) |
| 查看哪些场景做过实测、如何复测 | [P0 修复与复测记录](monitoring-platform/docs/P0-RETEST.md) |

## 使用边界

默认采用单中心部署，不提供跨机高可用。远端采集端默认不传日志。除明确限制为本机的端口外，请通过防火墙限制访问，不要把未鉴权的监控接口直接暴露到公网。配置备份不等同于历史数据备份。
