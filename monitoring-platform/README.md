# 监控平台部署（第三~七阶段）

> 多机部署或升级请先阅读 [主机接入与平台自监控](docs/FLEET.md)，新增「监控平台健康与主机接入」看板。
> 每日巡检与报告用法见 [INSPECTION.md](docs/INSPECTION.md)。

《基于 Docker 容器化的服务器监控与日志分析平台》——

- 第三阶段：Docker Compose 搭建监控平台基础环境；
- 第四阶段：完善 **Prometheus** 监控功能（Linux 服务器指标 + Docker 容器指标 + 企业级告警规则）；
- 第五阶段：**Grafana** 生产看板（Linux 服务器监控 + Docker 容器监控 + 监控总览三张 Dashboard，总览含 Loki 日志面板）；
- 第六阶段：**Loki + Promtail** 日志分析能力（Docker 容器日志采集 + Nginx 访问日志采集 + 错误日志查询）；
- 第七阶段：**Alertmanager** 告警通知能力（CPU/内存/磁盘/容器停止 4 类告警 + 路由/抑制/通知分发）。
- 第八阶段：**Python 自动化巡检与每日运维报告**（主机、容器、平台组件、告警、日志与备份检查）。

> 📖 指标监控详细配置见 **[docs/PROMETHEUS.md](docs/PROMETHEUS.md)**；
> 📊 Grafana 看板设计见 **[docs/GRAFANA_DASHBOARDS.md](docs/GRAFANA_DASHBOARDS.md)**；
> 🔎 日志流转流程见 **[docs/LOGGING.md](docs/LOGGING.md)**；
> 📚 LogQL 查询案例 / 企业排查场景见 **[docs/LOKI.md](docs/LOKI.md)**；
> 🔔 告警规则 / Alertmanager 配置 / 测试与生产处理流程见 **[docs/ALERTMANAGER.md](docs/ALERTMANAGER.md)**。

## 组件清单

| 组件 | 镜像 | 端口 | 说明 |
|---|---|---|---|
| Prometheus | prom/prometheus:v2.53.1 | 9090 | 指标采集 / 存储 / 查询 |
| Grafana | grafana/grafana:11.2.2 | 3000 | 统一可视化（指标 + 日志） |
| Node Exporter | prom/node-exporter:v1.8.2 | 9100 | 宿主机指标采集 |
| cAdvisor | gcr.io/cadvisor/cadvisor:v0.49.1 | 8080 | 容器运行时指标采集 |
| **Loki** | grafana/loki:3.2.1 | **3100** | 日志聚合存储 / 查询引擎（LogQL） |
| **Promtail** | grafana/promtail:3.2.1 | **9080** | 日志采集代理（容器 + Nginx） |
| **Alertmanager** | prom/alertmanager:v0.27.0 | **9093** | 告警接收 / 分组 / 抑制 / 通知分发 |
| **webhook-receiver** | python:3.12-alpine | **5001** | 告警通知演示接收器（Webhook，可替换为钉钉/企微/飞书） |
| nginx（示例） | nginx:1.27-alpine | 8081 | 示例业务容器（演示日志采集） |

## 目录结构

```
monitoring-platform/
├── docker-compose.yml                  # 编排文件（含 loki / promtail / nginx 示例）
├── .env.example                        # 环境变量模板（Grafana 密码等）
├── README.md                           # 本文档
├── loki/
│   └── config.yml                      # Loki 配置（存储 / 保留期 / 限额）
├── promtail/
│   └── config.yml                      # Promtail 配置（容器日志 + Nginx 访问日志）
├── nginx/
│   └── nginx.conf                      # 示例业务容器配置（JSON 访问日志）
├── alertmanager/                       # 告警通知
│   ├── alertmanager.yml                # 路由 / 接收器 / 抑制 / 模板
│   └── templates/
│       └── alertmanager.tmpl           # 告警通知模板（标题/正文）
├── webhook/
│   └── server.py                       # 告警 Webhook 演示接收器（通知 → stdout → Loki）
├── prometheus/
│   ├── prometheus.yml                  # Prometheus 主配置（抓取目标 + Alertmanager 对接）
│   ├── targets/                        # 动态目标清单（file_sd_configs）
│   │   ├── node/hosts.yml              #   Linux 服务器清单
│   │   └── cadvisor/hosts.yml          #   Docker 主机清单
│   └── rules/                          # 告警规则
│       ├── node_alerts.yml             #   宿主机：CPU/内存/磁盘/IO/负载/宕机
│       └── container_alerts.yml        #   容器：CPU/内存/运行状态/反复重启
├── docs/
│   ├── PROMETHEUS.md                   # Prometheus 运维指南（配置解释/PromQL/验证）
│   ├── GRAFANA_DASHBOARDS.md           # Grafana Dashboard 设计文档
│   ├── LOGGING.md                      # 日志流转流程（Pipeline 分步说明）
│   ├── LOKI.md                         # Loki 日志分析指南（LogQL/企业排查场景）
│   └── ALERTMANAGER.md                 # Alertmanager 告警指南（规则/流程/测试/生产处理）
├── grafana/
│   ├── provisioning/
│   │   ├── datasources/
│   │   │   ├── prometheus.yml          # 自动注册 Prometheus 数据源
│   │   │   └── loki.yml                # 自动注册 Loki 数据源
│   │   └── dashboards/dashboards.yml   # 自动加载看板
│   └── dashboards/
│       ├── monitoring-overview.json    # 监控总览看板
│       ├── linux-server-monitoring.json    # Linux 服务器监控看板
│       └── docker-container-monitoring.json # Docker 容器监控看板
└── deploy/                             # 部署脚本（环境检查/部署/启动/健康检查/备份，详见 deploy/README.md）
```

## 快速启动

```bash
# 1. 进入项目目录
cd monitoring-platform

# 2. 准备环境变量（可选，默认 admin/admin123）
cp .env.example .env

# 3. 启动全部服务（后台运行，含 Loki / Promtail / Nginx 示例）
docker compose up -d

# 4. 查看运行状态
docker compose ps
```

## 访问入口

| 服务 | 地址 | 默认账号 |
|---|---|---|
| Grafana | http://<服务器IP>:3000 | admin / admin123 |
| Prometheus | http://<服务器IP>:9090 | 无认证 |
| Node Exporter | http://<服务器IP>:9100/metrics | 无认证 |
| cAdvisor | http://<服务器IP>:8080/metrics | 无认证 |
| **Loki** | http://<服务器IP>:3100/ready | 无认证 |
| **Promtail** | http://<服务器IP>:9080/targets | 无认证 |
| **Alertmanager** | http://<服务器IP>:9093 | 无认证 |
| **Webhook 接收器** | http://<服务器IP>:5001 | 无认证 |
| **Nginx 示例** | http://<服务器IP>:8081 | - |

> 生产环境建议：Grafana 只对堡垒机/办公网开放，其余端口仅内网可达。

## 常用运维命令

```bash
docker compose ps                          # 查看容器状态
docker compose logs -f loki                # 查看 Loki 日志
docker compose logs -f promtail            # 查看 Promtail 采集日志
docker compose restart promtail            # 重启指定服务
docker compose down                        # 停止并删除容器（保留数据卷）
docker compose down -v                     # 停止并删除容器 + 数据卷（慎用！）
docker compose config                      # 校验编排配置
```

## 数据持久化说明

- `prometheus-data`：Prometheus TSDB 时序数据（命名卷）
- `grafana-data`：Grafana 配置 / 插件 / 用户数据（命名卷）
- `loki-data`：Loki 日志索引 + chunk 数据（命名卷，保留 14 天自动清理）
- 配置通过 bind mount 挂载进容器，改动配置后：

```bash
# Prometheus 热加载配置（无需重启）
curl -X POST http://localhost:9090/-/reload
# Loki / Promtail 改动配置后重启容器生效
docker compose restart loki promtail
```

## 服务状态验证

```bash
# 1. 容器全部 running
docker compose ps

# 2. 探活
curl -sf http://localhost:9090/-/healthy && echo "Prometheus OK"
curl -sf http://localhost:3000/api/health && echo "Grafana OK"
curl -sf http://localhost:9100/metrics >/dev/null && echo "NodeExporter OK"
curl -sf http://localhost:8080/metrics >/dev/null && echo "cAdvisor OK"
curl -sf http://localhost:3100/ready && echo "Loki OK"
curl -sf http://localhost:9080/targets >/dev/null && echo "Promtail OK"
curl -sf http://localhost:9093/-/healthy && echo "Alertmanager OK"

# 3. Prometheus 抓取目标状态（Targets 页面全 UP）
curl -s 'http://localhost:9090/api/v1/targets' | jq '.data.activeTargets[] | {job: .labels.job, health}'

# 3.1 Prometheus 已注册 Alertmanager
curl -s 'http://localhost:9090/api/v1/alertmanagers' | jq '.data.activeAlertmanagers'

# 4. 校验 Prometheus 配置 / 告警规则
cd monitoring-platform
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec prometheus promtool check rules /etc/prometheus/rules/node_alerts.yml
docker compose exec prometheus promtool check rules /etc/prometheus/rules/container_alerts.yml

# 4.1 校验 Alertmanager 配置
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml

# 5. 查看告警规则状态
curl -s 'http://localhost:9090/api/v1/rules' | jq '.data.groups[].name'

# 6. 日志链路验证：Grafana Explore 选 Loki，输入 {job="docker"} 应能看到容器日志
```

## 已完成 / 下一步

**本阶段已完成**

- ✅ Prometheus 抓取配置完善：Node Exporter（Linux 指标）+ cAdvisor（容器指标）
- ✅ 动态目标清单（file_sd_configs）：新增服务器/主机免重启
- ✅ 企业级告警规则：宿主机 + 容器
- ✅ Grafana 生产看板：Linux 服务器监控 + Docker 容器监控
- ✅ **Loki 日志存储引擎**：本地文件系统 + TSDB 索引 + 14 天保留自动清理
- ✅ **Promtail 日志采集**：Docker 容器日志（docker_sd 自动发现）+ Nginx 访问日志（JSON 解析）
- ✅ **错误日志查询**：`level` / `stream="stderr"` / `logtype="error"` 多维过滤，LogQL 聚合统计
- ✅ **Grafana Loki 数据源**：自动注册，Explore 直接查询
- ✅ **日志流转流程文档**（docs/LOGGING.md）+ **LogQL 案例 / 企业排查场景**（docs/LOKI.md）
- ✅ **Alertmanager 告警通知**：路由 / 分组 / 抑制 / 静默 / 模板（docs/ALERTMANAGER.md）
- ✅ **告警规则对齐需求**：CPU>90% 持续 5 分钟、内存>85%、磁盘剩余<10%、容器停止运行
- ✅ **Prometheus 对接 Alertmanager**：alerting 段 + 服务编排 + 数据卷持久化
- ✅ **容器停止告警**：按主机比对预期服务，区分采集失败和具名指标全部缺失。
- ✅ **告警通知闭环**：内置 `webhook-receiver` 接收 Alertmanager 通知并写入 Loki 可检索
- ✅ **Grafana 顶部 Gauge 仪表盘**：CPU/内存/磁盘使用率改为 Gauge，阈值色带直观可读

**下一步（后续阶段）**

- Grafana 告警通知渠道
- Loki 对象存储后端（MinIO/S3）与多副本高可用
- 告警网关（Alertmanager Webhook Translator → 钉钉/企微/飞书统一分发）
