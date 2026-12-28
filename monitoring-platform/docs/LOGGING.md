# 第六阶段：Alloy 日志采集、远端接入与迁移

> 对应《基于 Docker 容器化的服务器监控与日志分析平台》第六阶段交付：日志分析能力。
> 本文说明日志从产生到可查询的完整链路，以及每一步做了什么、遇到问题如何定位。

---

## 一、总体数据流

```
┌─────────────── 日志源 ───────────────┐
│  ① Docker 容器 stdout/stderr         │
│     （Java/Go/Python 业务服务）      │
│                                      │
│  ② Nginx access.log / error.log      │
│     （JSON 格式，文件落盘）           │
└──────────────┬───────────────────────┘
               │ 采集
               ▼
        ┌────────────────┐
        │  Alloy :9080    │  服务发现容器 + 监听日志文件
        │  · Docker       │  · 打标签（job="docker" / container / compose_service / stream）
        │  · json 解析    │  · 提取时间戳 / level
        └────────┬───────┘
                 │  HTTP Push（/loki/api/v1/push）
                 ▼
        ┌────────────────┐
        │  Loki :3100     │  日志聚合存储 / 查询引擎
        │  · 标签索引     │  · TSDB 索引 + chunk 压缩存储
        │  · 保留 14 天   │  · LogQL 查询
        └────────┬───────┘
                 │  LogQL 查询 / 数据源
                 ▼
        ┌────────────────┐
        │  Grafana :3000  │  日志探索（Explore）+ 看板 + 告警
        └────────────────┘
```

## 二、分步说明

### 第 1 步：日志产生

| 日志源 | 形态 | 说明 |
|---|---|---|
| 容器 stdout/stderr | 标准输出流 | 业务容器打日志（logback/log4j2/gin/zap 等输出到 stdout） |
| Nginx 访问日志 | 文件 `access.log` | 建议开启 JSON 格式，便于结构化解析（见下方 nginx.conf 示例） |
| Nginx 错误日志 | 文件 `error.log` | 4xx/5xx、TLS、上游连接错误等 |

### 第 2 步：Alloy 采集与加工

- **Docker 容器日志**：通过 `discovery.docker` 和 `loki.source.docker` 发现容器，
  采集其 stdout/stderr，并打上 `container` / `compose_service` / `compose_project` / `image` / `stream` 标签。
  新增容器自动纳入，**无需改配置**。
- **Nginx 日志**：`loki.source.file` 分别监听 `/var/log/nginx/access.log` 与 `error.log`，显式设置 `logtype`。采集时读取访问时间，查询时使用 `| json` 提取 `status`、`remote_addr` 等；不把 IP 或请求全文写成标签。

### 第 3 步：Loki 存储与索引

- Alloy 通过 `POST /loki/api/v1/push` 将日志批量推送给 Loki。
- Loki 以**标签 + 时间戳**建立索引（TSDB 引擎），日志正文压缩后存为 chunk。
- 保留策略：默认保留 **14 天**（`limits_config.retention_period: 336h`），由 `compactor`（`retention_enabled: true`）定期清理。

### 第 4 步：Grafana 查询与展示

- Grafana 已自动注册 Loki 数据源（`grafana/provisioning/datasources/loki.yml`）。
- 在 **Explore → 数据源选择 Loki**，用 LogQL 查询日志；也可在告警规则中引用 LogQL。

## 三、Nginx JSON 日志配置（已内置）

示例业务容器已挂载 `nginx/nginx.conf`，access.log 输出为 JSON，便于 Loki 查询时解析：

```nginx
# nginx/nginx.conf —— log_format 片段
http {
    log_format json_combined escape=json
        '{'
        '"remote_addr":"$remote_addr",'
        '"remote_user":"$remote_user",'
        '"time_local":"$time_local",'
        '"request":"$request",'
        '"status":$status,'
        '"body_bytes_sent":$body_bytes_sent,'
        '"http_referer":"$http_referer",'
        '"http_user_agent":"$http_user_agent",'
        '"request_time":$request_time,'
        '"upstream_response_time":"$upstream_response_time"'
        '}';

    access_log /var/log/nginx/access.log json_combined;
}
```

> Alloy 从 `time_local` 读取时间戳。业务日志使用其他格式时，应同步调整处理阶段。

## 四、如何验证日志已入库

```bash
# 1. Alloy 进程是否就绪（不等于已写入 Loki）
curl -fsS http://127.0.0.1:9080/-/ready

# 2. 直接查询 Loki（LogQL 统计日志条数）
curl -fsSG 'http://127.0.0.1:3100/loki/api/v1/query_range' \
  --data-urlencode 'query={job="docker"}' \
  --data-urlencode 'since=1h' \
  --data-urlencode 'limit=5' | jq .data.result

# 3. Grafana Explore 里选 Loki 数据源，输入 {job="docker"} 应能看到日志

# 4. 核对采集失败、重试和丢弃
curl -fsS http://127.0.0.1:9080/metrics | grep '^loki_write_'
```

## 五、常见问题定位（排障速查）

| 现象 | 可能原因 | 排查手段 |
|---|---|---|
| 容器日志采不到 | docker.sock 未挂载 / 权限不足 | `docker compose logs alloy` 看报错 |
| 新容器没日志 | 容器启动晚于 Alloy | Docker 每 5 秒刷新，查看组件发现结果与日志驱动 |
| Nginx 日志采不到 | 日志目录未挂载 / 路径不匹配 | 检查 compose 挂载 `/var/log/nginx` 及 `__path__` 是否指向具体日志文件 |
| JSON 字段解析不出 | Nginx 日志不是 JSON 格式 | 先看原文 `{logtype="access"}`，再对照 log_format |
| 日志重复推送 | positions 未持久化 | 确认 positions 落在持久化目录 |
| 查询慢/超时 | 标签基数过大或查询范围过大 | 收紧时间范围，用 `{container="xxx"}` 精确过滤 |

## 六、接入远端主机

中心机 Loki 默认只监听宿主机回环地址。先在中心机部署自有 HTTPS 写入代理，要求有效证书、每台采集机独立 Bearer 令牌和来源限制；只转发 `POST /loki/api/v1/push` 到本机 3100。拒绝没有授权的请求，不转发查询接口。仓库不自带公网入口或真实凭据。

保留 `agent/` 与 `alloy/` 的相对位置。在远端 `agent/` 目录准备私有 `.env`，例如：

```dotenv
AGENT_IP=192.0.2.12
LOG_HOSTNAME=prod-web-02
LOG_ENV=prod
LOG_TEAM=operations
LOG_PROJECT=mall
LOG_REGION=east
LOKI_PUSH_HOST=logs.example.invalid
LOKI_TOKEN_FILE=/etc/monitoring/loki-token
APP_LOG_DIR=/srv/app/logs
```

替换示例地址。`LOKI_PUSH_HOST` 只填主机名及可选端口。令牌路径必须是已存在、受限的普通文件，内容仅包含令牌。应用目录必须存在。复核 `/var/log`、Docker Socket 和应用日志的访问许可及敏感字段处理，避免重复收集同一条日志。

```bash
docker compose -f docker-compose.yml -f logs.compose.yml config -q
docker compose -f docker-compose.yml -f logs.compose.yml up -d
docker compose -f docker-compose.yml -f logs.compose.yml logs --tail=50 alloy
```

在中心 Loki 查询 `{hostname="prod-web-02",job="docker",compose_service="log-heartbeat"} |= "monitor-canary-agent"`。另查 `job="system"`（syslog/messages 文件）与 `job="application"`（应用目录 `*.log`，合并多行）。仅有 journald、没有这些文件的主机不自动接入系统日志。写入成功后在中心清单设置 `"logs":true`，执行 `bash deploy/monitor.sh inventory`。网关回查最近 90 秒的 Docker 心跳，预期主机持续缺失 2 分钟触发 `AgentLogSourceSilent`。心跳不覆盖每个文件，验收要另外写入无敏感信息的业务测试行并回查。

## 七、从 Promtail 升级

1. 备份旧配置、日志目录和位置卷，记录最后一条可查日志。旧目录 `promtail/` 仅用于迁移对照，Compose 不再启动该服务。
2. 在**旧版本目录**停止 Promtail，确认无第二个采集进程在写；不要删卷。首次跨版本服务清单变化，不走自动回滚发布。保留原项目名、原 `promtail-positions` 卷和文件绝对路径，清单内服务名由 `promtail` 替换为 `alloy` 并加入 `ops-console`，重新同步清单。
3. 新版本把 `/positions/positions.yaml` 作为旧 Nginx 文件断点，Alloy 状态保存至 `/positions/alloy`。用实际日志核对切换时间前后的重复与缺口。文件偏移演练不能证明 Docker 流断点完全兼容；先在试点主机验证。不要同时启用新旧采集器。
4. 检查 `/-/ready`、两路心跳、Loki 标签与落库样本。若回退，先停 Alloy、恢复旧配置与切换前快照，单独核对切换区间；不得把旧断点直接当作最新位置。
