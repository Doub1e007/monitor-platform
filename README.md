<p align="center">
  <strong>基于 Docker 容器化的服务器监控与日志分析平台</strong>
</p>

<p align="center">
  Prometheus · Grafana · Node Exporter · cAdvisor · Loki · Promtail · Alertmanager
</p>

<p align="center">
  <a href="monitoring-platform/"><img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose"/></a>
  <a href="monitoring-platform/prometheus/prometheus.yml"><img src="https://img.shields.io/badge/Prometheus-2.53-E6522C?style=flat-square&logo=prometheus&logoColor=white" alt="Prometheus"/></a>
  <a href="monitoring-platform/docker-compose.yml"><img src="https://img.shields.io/badge/Grafana-11.2-F46800?style=flat-square&logo=grafana&logoColor=white" alt="Grafana"/></a>
  <a href="monitoring-platform/docs/"><img src="https://img.shields.io/badge/docs-全阶段覆盖-2ea043?style=flat-square" alt="Docs"/></a>
</p>

<p align="center">
  <a href="#项目简介">项目简介</a> ·
  <a href="#技术架构">技术架构</a> ·
  <a href="#功能特性">功能特性</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#项目结构">项目结构</a> ·
  <a href="#文档导航">文档导航</a>
</p>

---

## 项目简介

**自动化巡检**：在 `monitoring-platform` 下执行 `bash deploy/monitor.sh inspect`，生成 [每日运维报告](monitoring-platform/docs/INSPECTION.md)。

**多机接入与平台自监控**：[部署采集端、维护清单、配置独立心跳和验收](monitoring-platform/docs/FLEET.md)。

一套面向**中小企业场景**的、基于 **Docker 容器化**的一体化**可观测平台**：统一采集 Linux 服务器指标与 Docker 容器指标，集中存储时序数据与日志，提供可视化看板与企业级告警通知。

项目从 **架构设计 → 环境规划 → 部署落地 → 指标监控 → 可视化看板 → 日志分析 → 告警通知 → 故障演练** 全流程交付，覆盖 Linux 运维 / DevOps 工程师日常工作的完整闭环，是一套开箱即用的监控方案。

| 项目 | 说明 |
|------|------|
| 项目名称 | 《基于 Docker 容器化的服务器监控与日志分析平台》 |
| 部署方式 | Docker Compose 一键编排 |
| 部署规模 | 单机 Docker Compose 完整复现全链路；`file_sd_configs` 支持扩展到多台服务器/主机 |
| 服务形态 | 9 个容器：Prometheus / Grafana / Node Exporter / cAdvisor / Loki / Promtail / Alertmanager / Nginx(示例业务) / Webhook 接收器 |
| 适用对象 | 中小企业单机/少量服务器环境，Linux 运维 / DevOps 工程师 |
| 数据保留 | 指标 15 天 · 日志 14 天（可配置） |
| 文档语言 | 全中文 |

---

## 技术架构

```
┌─────────────────────────── 被监控对象 ───────────────────────────┐
│  Linux 服务器（宿主机）            Docker 容器                    │
│   └─ node-exporter:9100            └─ cadvisor:8080              │
└───────────────┬────────────────────────────────┬─────────────────┘
                │  /metrics (HTTP Pull)          │  /metrics (HTTP Pull)
                ▼                                ▼
        ┌───────────────────────────────────────────────┐
        │  Prometheus :9090                             │
        │  · 定时抓取 / 告警规则评估 / TSDB 存储         │
        │  · node_alerts + container_alerts 告警规则    │
        └───────────────┬───────────────────────────────┘
                        │  查询                  │  告警
                        ▼                        ▼
                   Grafana :3000          Alertmanager :9093
                   （指标看板 + 日志）      （分组/抑制/通知分发）
                        ▲
        ┌───────────────┴───────────────────────────────┐
        │  Loki :3100（日志存储/查询）  ◀── Push :3100  │
        │                                               │
        │  Promtail :9080（容器日志 + Nginx 日志采集）   │
        └───────────────────────────────────────────────┘
```

**数据流转**：

- **指标采集（Pull）**：Prometheus 定时拉取 Node Exporter（宿主机 CPU/内存/磁盘/IO/网络/负载）与 cAdvisor（容器 CPU/内存/网络/运行状态）指标；
- **日志采集（Push）**：Promtail 通过 Docker Socket 服务发现采集容器日志、监听 Nginx 访问日志，统一推送至 Loki 存储与查询；
- **可视化**：Grafana 通过 Provisioning 自动注册 Prometheus / Loki 数据源并加载三张生产看板；
- **告警通知**：Prometheus 依据告警规则触发，Alertmanager 负责分组、抑制、静默与多通道通知分发。

---

## 功能特性

### ✅ 指标监控（Prometheus + Node Exporter + cAdvisor）

- **Linux 服务器指标**：CPU、内存、磁盘空间、磁盘 IO、网络流量、系统负载
- **Docker 容器指标**：容器 CPU、容器内存、容器网络、容器运行状态、重启次数
- **动态目标清单**：`file_sd_configs` 配置，新增/下线服务器免重启热生效
- **企业级告警规则**：主机 CPU >90% 持续 5 分钟、内存 >85%、磁盘剩余 <10%、容器停止等

### 📊 可视化看板（Grafana）

- **Linux 服务器监控看板**：总览 + CPU/内存/磁盘/IO/网络/Load 分组下钻
- **Docker 容器监控看板**：容器资源、网络、运行状态多维度监控
- **监控总览看板**：核心指标一屏总览
- 看板 PromQL 与告警规则**口径一致**，红色即预警；模板变量支持按服务器/容器过滤

### 🔎 日志分析（Loki + Promtail）

- **容器日志采集**：docker_sd 自动发现，无需逐容器配置
- **Nginx 访问日志采集**：JSON 解析为结构化字段
- **LogQL 多维查询**：按 `level` / `stream="stderr"` / `logtype="error"` 快速过滤，聚合统计

### 🔔 告警通知（Alertmanager）

- 4 类核心告警：CPU / 内存 / 磁盘 / 容器停止
- 路由、分组、抑制、静默、通知模板完整配置
- 对接钉钉 / 企业微信 / 邮件等 Webhook 通道（出站通知）

### 🛠 运维自动化（deploy/）

- 一键运维入口：环境检查 → 配置备份 → 自动部署 → 健康检查
- 6 个 Shell 脚本 + 1 个公共函数库，覆盖部署、启动、监控、备份全链路

### 📚 文档（docs/）

- Prometheus / Grafana / Loki / Alertmanager 各组件配置说明与运维指南
- 部署脚本使用说明（deploy/README.md）

---

## 快速开始

```bash
# 1. 进入监控平台目录
cd monitoring-platform

# 2. 准备环境变量（可选，默认 admin/admin123）
cp .env.example .env

# 3. 一键启动全部服务
docker compose up -d

# 4. 查看运行状态
docker compose ps

# 5. 打开 Grafana 看板
# 浏览器访问 http://<服务器IP>:3000 （admin / admin123）
```

> 前置要求：已安装 Docker Engine 与 Docker Compose v2。

### 服务访问入口

| 服务 | 地址 | 默认账号 |
|---|---|---|
| Grafana | http://`<服务器IP>`:3000 | admin / admin123 |
| Prometheus | http://`<服务器IP>`:9090 | 无认证 |
| Alertmanager | http://`<服务器IP>`:9093 | 无认证 |
| Node Exporter | http://`<服务器IP>`:9100/metrics | 无认证 |
| cAdvisor | http://`<服务器IP>`:8080/metrics | 无认证 |
| Loki | http://`<服务器IP>`:3100/ready | 无认证 |
| Promtail | http://`<服务器IP>`:9080/targets | 无认证 |
| Webhook 接收器 | http://`<服务器IP>`:5001 | 无认证 |
| Nginx 示例 | http://`<服务器IP>`:8081 | - |

> 生产建议：仅 Grafana 对堡垒机/办公网开放，其余端口仅内网可达。

---

## 项目结构

```
monitor/                              # 仓库根目录
├── README.md                         # 主仓库说明（本文档）
├── monitoring-platform/              # ★ 监控平台项目主体
│   ├── docker-compose.yml            # 一键编排（8 个服务）
│   ├── .env.example                  # 环境变量模板
│   ├── README.md                     # 部署与运维文档
│   ├── prometheus/                   # 指标采集：主配置 / 告警规则 / 动态目标
│   ├── grafana/                      # 可视化：provisioning 自动注册 + 3 张看板
│   ├── loki/                         # 日志存储引擎配置
│   ├── promtail/                     # 日志采集代理配置
│   ├── alertmanager/                 # 告警通知：路由 / 模板
│   ├── nginx/                        # 示例业务容器配置（JSON 访问日志）
│   ├── deploy/                       # 运维自动化脚本（6 个脚本 + 公共函数库）
│   └── docs/                         # 各组件配置与运维文档
└── .gitignore                        # Git 忽略规则
```

详细目录说明见 [monitoring-platform/README.md](monitoring-platform/README.md)。

---

## 文档导航

| 文档 | 内容 | 对应阶段 |
|---|---|---|
| [monitoring-platform/README.md](monitoring-platform/README.md) | 部署、访问入口、运维命令、数据持久化 | 第三~七阶段 |
| [docs/PROMETHEUS.md](monitoring-platform/docs/PROMETHEUS.md) | Prometheus 配置逐项解释 / Target 验证 / 常用 PromQL | 第四阶段 |
| [docs/GRAFANA_DASHBOARDS.md](monitoring-platform/docs/GRAFANA_DASHBOARDS.md) | 生产看板设计思路与 PromQL | 第五阶段 |
| [docs/LOGGING.md](monitoring-platform/docs/LOGGING.md) | 日志流转流程（Pipeline 分步说明） | 第六阶段 |
| [docs/LOKI.md](monitoring-platform/docs/LOKI.md) | LogQL 查询案例 / 企业排查场景 | 第六阶段 |
| [docs/ALERTMANAGER.md](monitoring-platform/docs/ALERTMANAGER.md) | 告警规则 / 路由 / 测试与生产处理流程 | 第七阶段 |
| [deploy/README.md](monitoring-platform/deploy/README.md) | 运维自动化脚本使用说明 | 运维自动化 |

---

## 免责声明

本项目仅用于学习与研究；监控数据仅反映系统运行状态，不保证生产环境绝对可靠。生产部署请按企业安全规范加固：修改 Grafana 默认密码、收敛暴露端口、配置防火墙白名单，并为 Prometheus / Alertmanager / Loki 等组件补充鉴权与 TLS（本示例为便于本地复现，均为无鉴权明文 HTTP）。

---

<p align="center">
  <sub>如果这套监控平台对你有帮助，欢迎 Star ⭐</sub>
</p>
