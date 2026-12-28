# 第二阶段：环境规划与部署前检查

[全部文档](../../README.md#文档导航) · [上一步：架构设计](ARCHITECTURE.md) · [下一步：平台部署](../README.md)

本阶段只检查条件，不启动平台。以下命令在 Linux 中心机的 `monitoring-platform/` 目录执行。

## 1. 确定节点与权限

| 节点 | 运行条件 | 预先确认 |
| --- | --- | --- |
| 中心机 | Linux、Docker Engine、Compose v2、Bash、Python 3.8+、curl、tar、sha256sum | 可拉取镜像，运维账号可执行 Docker 命令并写入项目目录 |
| 被监控机（可选） | Linux、Docker、Compose v2 | 选择中心机可达的内网地址，按[采集端说明](FLEET.md)设置 `AGENT_IP` |
| 独立心跳节点（生产建议） | Bash、curl、flock、Python 3；或 Docker Compose 观测栈 | 与中心机不在同一故障域，能通过受控入口访问心跳，并可独立发出通知 |
| 异地备份机（可选） | SSH 服务、sha256sum、专用目录 | 中心机有 ssh/scp，使用专用账号，验证主机身份和非交互登录 |

中心机的 Node Exporter 读取宿主机目录，cAdvisor 使用特权模式，Alloy 读取 Docker Socket。只读挂载 Socket 不等于只读 API，请仅在可信主机使用。值班台不挂载 Docker Socket。Windows 桌面环境可运行部分测试，不能代替真实 Linux 主机验收。

## 2. 核对网络和端口

默认 Compose 网络使用 `172.28.0.0/16`。检查 `ip route` 和现有 Docker 网络，避免与内网、VPN 或其他项目重叠。已有同名容器也会影响部署。需要改动时先核对[编排文件](../docker-compose.yml)与[健康检查地址](../deploy/lib/common.sh)。

| 来源 → 目的地 | TCP 端口 | 访问策略 |
| --- | --- | --- |
| 运维终端 → 中心机 | 3000、8090 | Grafana 与值班台默认回环绑定，通过 SSH 转发或受控 HTTPS 代理访问 |
| 中心机 → 远端采集端 | 9100、8080 | 仅允许中心机访问主机与容器指标 |
| 中心机本机 | 9090、9093、3100、9080、9100、8080、8081 | 默认绑定回环；8081 为示例 Nginx，不是管理后台 |
| 远端 Alloy → 写入代理 | 443 或自定义 TLS 端口 | 独立令牌，只转发 `POST /loki/api/v1/push`，不要直接开放 Loki |
| 中心机本机 | 5001、9115 | 仅绑定回环地址。外部心跳只代理 `GET /heartbeat`，不开放整个网关 |
| 探测器、通知网关 → 业务和渠道 | 按目标 URL | 分别核对 DNS、出口策略、证书和超时 |

## 3. 估算空间与保留期

默认指标保留 15 天，日志保留 14 天。分别查看 Docker 数据目录和项目目录的可用空间；若共用分区，不要把两处可用空间相加。预检脚本对 Docker 数据目录不足 10 GiB、项目目录不足 20 GiB 给出警告，这不是生产容量承诺。

试运行后按每日指标与日志的实际落盘增量乘以各自保留天数，再计入本地备份、Nginx 日志、索引和增长余量。确认日志轮转、备份保留策略及磁盘告警的负责人。

## 4. 执行预检

```bash
docker info --format '{{.DockerRootDir}}'
docker compose version
python3 --version
command -v curl tar sha256sum
df -h .
docker compose config -q
python3 -B deploy/inventory.py --check
STRICT_MODE=1 bash deploy/check_env.sh
```

若刚修改清单，先执行 `python3 -B deploy/inventory.py` 生成目标，再执行 `--check`。生产模式项目磁盘至少需要 20 GiB。已部署环境出现端口占用时，先确认是否为现有平台，避免直接停止其他服务。远程使用示例：`ssh -N -L 3000:127.0.0.1:3000 -L 8090:127.0.0.1:8090 用户名@中心机`。

**进入下一阶段的条件**：版本与权限符合要求，地址、网段和端口无冲突，编排及清单校验通过，磁盘警告已评估。接下来按[第三阶段：平台部署与验收](../README.md)设置 `.env` 并启动。
