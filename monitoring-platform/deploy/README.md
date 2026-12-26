# 运维自动化脚本（deploy/）

> 当前版本部署验收、异地备份校验与恢复请按[运维手册](../docs/OPERATIONS.md)执行。旧版只记录远端失败警告的行为已取消。

《基于 Docker 容器化的服务器监控与日志分析平台》运维自动化模块，覆盖 **环境检查 → 自动部署 → 启动服务 → 健康检查 → 配置备份** 完整运维链路。

## 快速开始

```bash
# 一键运维（推荐）：环境检查 → 配置备份 → 自动部署 → 健康检查
cd monitoring-platform
bash deploy/monitor.sh all

# 或分步执行
bash deploy/check_env.sh     # 1. 环境检查
bash deploy/deploy.sh        # 2. 自动部署
bash deploy/start.sh         # 3. 启动服务
bash deploy/health_check.sh  # 4. 健康检查
bash deploy/backup.sh        # 5. 配置备份
```

## 脚本总览

| 脚本 | 功能 | 依赖 |
|---|---|---|
| `monitor.sh` | 运维入口，聚合 all / check / deploy / start / stop / restart / status / health / backup / logs / inventory / inspect | 其余脚本 |
| `inventory.py` | 生成或检查主机清单、预期指标和采集目标 | Python 3.8+ |
| `readiness.py` | 查询实际采集目标、业务探测与严格模式日志心跳 | Python 3.8+、Prometheus |
| `check_env.sh` | 环境检查：Linux 版本、Docker 状态、Docker Compose、端口占用、磁盘空间 | `lib/common.sh` |
| `deploy.sh` | 自动部署：环境预检 → 准备 .env → 拉镜像 → 启动 → 健康检查 | `check_env.sh` |
| `start.sh` | 启动服务（默认核心监控组件，可指定服务 / --all）并等待就绪 | `lib/common.sh` |
| `health_check.sh` | 健康检查：容器状态 + 重启次数 + HTTP 探活 | `lib/common.sh` |
| `backup.sh` | 配置文件备份：打包 + 保留 N 份 + 可选远端同步 + 恢复 | `lib/common.sh` |
| `lib/common.sh` | 公共函数库：日志 / 颜色 / 锁 / 错误处理 / 探活 | - |

> 所有脚本均依赖 `lib/common.sh`，目录不可单独移动。

## 目录结构

```
monitoring-platform/
├── docker-compose.yml
├── .env / .env.example
├── prometheus/  alertmanager/  grafana/  loki/  promtail/
└── deploy/
    ├── monitor.sh        # 运维入口
    ├── check_env.sh      # 环境检查
    ├── deploy.sh         # 自动部署
    ├── start.sh          # 启动服务
    ├── health_check.sh   # 健康检查
    ├── backup.sh         # 配置备份
    ├── lib/
    │   └── common.sh     # 公共函数库
    └── README.md
```

## 子命令详解

### 1. 环境检查 `check_env.sh`

检查 **Linux 发行版 / 内核 / 架构**、**Docker 安装与守护进程**、**Docker Compose**、**监控平台所需端口**（3000/5001/8080/8081/9090/9093/9100/9080/3100）、**磁盘空间**。

```bash
bash deploy/check_env.sh                 # 输出报告（存在失败返回 1，但继续）
STRICT_MODE=1 bash deploy/check_env.sh   # 严格模式：失败即退出非 0
```

### 2. 自动部署 `deploy.sh`

按顺序执行：环境预检 → 创建目录 / 生成 `.env` → 校验编排配置 → 拉取镜像 → `docker compose up -d` → 服务就绪探活 → 输出访问入口。

```bash
bash deploy/deploy.sh
SKIP_ENV_CHECK=1 bash deploy/deploy.sh   # 跳过环境检查
STRICT_MODE=1 bash deploy/deploy.sh      # 环境检查失败即终止
```

> 首次部署会自动从 `.env.example` 生成 `.env`，**默认 Grafana 密码为 admin123，生产环境务必修改**。

### 3. 启动服务 `start.sh`

```bash
bash deploy/start.sh                      # 启动核心监控服务（不含示例 Nginx）
bash deploy/start.sh --all                # 启动全部服务（含 nginx 示例）
bash deploy/start.sh grafana prometheus   # 启动指定服务
```

### 4. 健康检查 `health_check.sh`

检查内容：容器是否存在、运行状态（running/restarting/exited）、**重启次数**（异常波动提示容器不稳定）、**HTTP 健康接口探活**。

```bash
bash deploy/health_check.sh               # 检查核心服务
bash deploy/health_check.sh --all         # 检查全部服务
bash deploy/health_check.sh --services loki promtail
STRICT_MODE=1 bash deploy/health_check.sh # 有失败即退出 1
```

### 5. 配置备份 `backup.sh`

备份 `docker-compose.yml`、`.env`、Prometheus / Alertmanager / Grafana / Loki / Promtail 全部配置文件，打包为 `backups/monitoring-config.<时间戳>.tar.gz`，**默认保留最近 7 份**。

```bash
bash deploy/backup.sh                          # 备份
BACKUP_KEEP=14 bash deploy/backup.sh           # 保留 14 份
RESTORE_DIR=/tmp/restore bash deploy/backup.sh --restore   # 从最新备份恢复
BACKUP_REMOTE_HOST=user@host BACKUP_REMOTE_DIR=/backup bash deploy/backup.sh  # 远端同步
```

### 6. 运维入口 `monitor.sh`

```bash
bash deploy/monitor.sh check            # 环境检查
bash deploy/monitor.sh deploy           # 自动部署
bash deploy/monitor.sh start [服务名...]
bash deploy/monitor.sh stop [--all]     # 停止（默认核心服务）
bash deploy/monitor.sh restart [服务名...]
bash deploy/monitor.sh status           # 容器状态
bash deploy/monitor.sh health [--all]
bash deploy/monitor.sh backup
bash deploy/monitor.sh logs <服务名>    # 跟踪日志
bash deploy/monitor.sh all              # 一键运维
```

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `LOG_DIR` | `monitoring-platform/logs` | 日志目录 |
| `BACKUP_DIR` | `monitoring-platform/backups` | 备份目录 |
| `BACKUP_KEEP` | `7` | 备份保留份数 |
| `STRICT_MODE` | `0` | 1=检查失败即终止 |
| `SKIP_ENV_CHECK` | `0` | 1=deploy 跳过环境检查 |
| `BACKUP_REMOTE_HOST` / `BACKUP_REMOTE_DIR` | 空 | 备份远端同步目标 |
| `PROJECT_ROOT` | 脚本上级目录 | 项目根目录（一般无需修改） |

## 日志与故障排查

- 每次运行日志写入 `logs/<脚本名>.<日期>.log`，包含完整时间戳与级别。
- 互斥锁：`logs/.locks/`，防止脚本并发执行（残留锁可手动删除）。
- 排查建议：
  - 容器未就绪 → `bash deploy/monitor.sh logs <服务名>` 查看日志
  - 容器反复重启 → `docker inspect <服务名> --format '{{.RestartCount}}'`，结合 `health_check.sh` 重启次数告警
  - 端口冲突 → `bash deploy/check_env.sh` 定位占用端口
  - 配置修改后需重启 → `bash deploy/monitor.sh restart <服务名>`（Prometheus 可热加载：`curl -X POST http://localhost:9090/-/reload`）

## 合规与安全提示

- 生产环境修改 Grafana 默认密码（`.env` 中 `GF_ADMIN_PASSWORD`）。
- 建议将本套脚本接入 **cron / systemd timer** 定期执行健康检查与备份：

```bash
# crontab 示例：每天 02:00 备份配置、08:00 健康检查
0 2 * * * cd /path/to/monitoring-platform && bash deploy/backup.sh >> logs/cron-backup.log 2>&1
0 8 * * * cd /path/to/monitoring-platform && bash deploy/health_check.sh >> logs/cron-health.log 2>&1
```
