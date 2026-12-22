# 日志流转流程（Logging Pipeline）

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
        │  Promtail :9080 │  服务发现容器 + 监听日志文件
        │  · docker_sd    │  · 打标签（job="docker" / container / compose_service / stream）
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

### 第 2 步：Promtail 采集与加工

- **Docker 容器日志**：通过 `docker_sd_configs` 连 Docker Engine API 自动发现所有容器，
  采集其 stdout/stderr，并打上 `container` / `compose_service` / `compose_project` / `image` / `stream` 标签。
  新增容器自动纳入，**无需改配置**。
- **Nginx 日志**：分别监听 `/var/log/nginx/access.log` 与 `error.log`，`logtype` 标签由 `static_configs` 显式声明（`relabel_configs` 阶段 `__path__` 仍是路径字面量，无法从文件名提取）；
  `access.log` 每行 JSON 解析成 `status` / `remote_addr` / `request` / `request_time` / `upstream_response_time` 等字段，`error.log` 保留纯文本原文。

### 第 3 步：Loki 存储与索引

- Promtail 通过 `POST /loki/api/v1/push` 将日志批量推送给 Loki。
- Loki 以**标签 + 时间戳**建立索引（TSDB 引擎），日志正文压缩后存为 chunk。
- 保留策略：默认保留 **14 天**（`limits_config.retention_period: 336h`），由 `compactor`（`retention_enabled: true`）定期清理。

### 第 4 步：Grafana 查询与展示

- Grafana 已自动注册 Loki 数据源（`grafana/provisioning/datasources/loki.yml`）。
- 在 **Explore → 数据源选择 Loki**，用 LogQL 查询日志；也可在告警规则中引用 LogQL。

## 三、Nginx JSON 日志配置（已内置）

示例业务容器已挂载 `nginx/nginx.conf`（见 docker-compose.yml），access.log 输出为 JSON，Promtail 才能解析出结构化字段：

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

> Promtail 中 `pipeline_stages.json` 解析的字段与此 log_format 一一对应。

## 四、如何验证日志已入库

```bash
# 1. Promtail 采集目标是否正常（Targets 页显示采集的容器/文件）
curl -sf http://localhost:9080/targets | head

# 2. 直接查询 Loki（LogQL 统计日志条数）
curl -s 'http://localhost:3100/loki/api/v1/query_range' \
  --data-urlencode 'query={job="docker"}' \
  --data-urlencode 'since=1h' \
  --data-urlencode 'limit=5' | jq .data.result

# 3. Grafana Explore 里选 Loki 数据源，输入 {job="docker"} 应能看到日志

# 4. 若日志未进来：优先看 Promtail 状态页 http://localhost:9080/targets
#    确认容器/文件是否在列表且 read_lines 在增长
```

## 五、常见问题定位（排障速查）

| 现象 | 可能原因 | 排查手段 |
|---|---|---|
| 容器日志采不到 | docker.sock 未挂载 / 权限不足 | `docker compose logs promtail` 看报错 |
| 新容器没日志 | 容器启动晚于 Promtail | `refresh_interval: 5s` 会自动发现，稍候即可 |
| Nginx 日志采不到 | 日志目录未挂载 / 路径不匹配 | 检查 compose 挂载 `/var/log/nginx` 及 `__path__` 是否指向具体日志文件 |
| JSON 字段解析不出 | Nginx 日志不是 JSON 格式 | 先看原文 `{logtype="access"}`，再对照 log_format |
| 日志重复推送 | positions 未持久化 | 确认 positions 落在持久化目录 |
| 查询慢/超时 | 标签基数过大或查询范围过大 | 收紧时间范围，用 `{container="xxx"}` 精确过滤 |
