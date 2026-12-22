# Loki + Promtail 日志分析运维指南

> 对应《基于 Docker 容器化的服务器监控与日志分析平台》第六阶段交付：日志分析能力。
> 本文覆盖：组件职责、配置说明、**日志流转流程**、**LogQL 查询案例**、**企业实战排查场景**。

---

## 一、组件职责

| 组件 | 镜像 | 端口 | 职责 |
|---|---|---|---|
| Loki | grafana/loki:3.2.1 | 3100 | 日志聚合存储 / 查询引擎（LogQL） |
| Promtail | grafana/promtail:3.2.1 | 9080 | 日志采集代理（容器 + Nginx 文件） |

> 采集对象：
> 1. **Docker 容器日志** —— Promtail 通过 docker.sock 服务发现，采集所有容器 stdout/stderr；
> 2. **Nginx 访问日志** —— Promtail 分别监听 `access.log` / `error.log`（`logtype` 标签区分），access.log 按 JSON 解析成结构化字段；
> 3. **错误日志查询** —— 通过 `level` / `logtype="error"` / `stream="stderr"` 标签快速过滤（见 LogQL 案例）。

## 二、目录结构（本阶段新增/修改）

```
monitoring-platform/
├── docker-compose.yml                  # 新增 loki / promtail / nginx 示例服务
├── loki/
│   └── config.yml                      # Loki 配置（存储/保留期/限额）
├── promtail/
│   └── config.yml                      # Promtail 配置（容器 + Nginx 采集）
├── grafana/provisioning/datasources/
│   └── loki.yml                        # Grafana 自动注册 Loki 数据源
└── docs/
    ├── LOGGING.md                      # 日志流转流程（Pipeline 分步说明）
    └── LOKI.md                         # 本文档（LogQL 案例 / 企业排查场景）
```

## 三、配置文件速查

### 3.1 `loki/config.yml` 关键项

| 配置 | 值 | 说明 |
|---|---|---|
| `storage.filesystem` | `/loki` | 本地文件系统存储（单机） |
| `schema_config` | TSDB / v13 | 当前稳定 schema，索引按天分表 |
| `limits_config.retention_period` | `336h`（14 天） | Loki 3.x 保留期归属 limits_config；Prometheus 则用启动参数 `--storage.tsdb.retention.time`，两者保留天数接近 |
| `limits_config.max_line_size` | `256KB` | 单条日志上限，避免 Java 堆栈等长日志被丢弃 |
| `limits_config.per_stream_rate_limit` | `3MB` / burst `15MB` | 单流写入限速（单位是 B/s，不是条/秒） |
| `compactor` | `retention_enabled: true` | 段名必须是 `compactor`（旧 `compactor_config` 无效），并指定 `delete_request_store: filesystem` 才能据此清理过期数据 |

### 3.2 `promtail/config.yml` 关键项

| 配置 | 说明 |
|---|---|
| `clients.url` | 推送到 `http://loki:3100/loki/api/v1/push` |
| `docker_sd_configs` | 自动发现 Docker 容器日志（每 5s 刷新） |
| `relabel_configs` | 打标签：`job="docker"`（必须显式补，Promtail 不会自动把 job_name 落到标签上，不补则 `{job="docker"}` 恒为空）/ `container` / `compose_service` / `stream` / `image` |
| `job_name: nginx` | 静态采集 `/var/log/nginx/access.log` 与 `error.log`，在 `static_configs.labels` 里显式声明 `logtype` / `env`；access.log 用 `match` 仅对 JSON 解析出 `status` / `remote_addr` 等字段，error.log 保留原文 |
| `positions.filename` | 采集断点持久化，重启不重复推送 |

## 四、LogQL 查询案例

> LogQL 语法基础：
> - 标签选择器：`{job="docker"}`、`{container="nginx"}`，可叠加 `,`（AND）/ `|=` / `!=`；
> - 行过滤：`|= "关键字"`、`|~ "正则"`、`!~ "排除"`；
> - 解析：`| json`、`| logfmt`、`| regexp`；
> - 聚合：`count_over_time`、`rate`、`sum by (...)`。

### 4.1 基础查询

```logql
# 查所有 Docker 容器日志（最近 1h）
{job="docker"}

# 查 nginx 容器日志
{container="nginx"}

# 查 compose 项目 monitoring 下所有容器日志
{compose_project="monitoring"}

# 查标准错误流（容器级错误）
{stream="stderr"}

# 按关键字过滤（在标签选择基础上叠加）
{container="api-server"} |= "ERROR"

# 按正则过滤（排除心跳/健康检查日志）
{job="nginx"} |~ "GET /(api/health|actuator/health)"
```

### 4.2 结构化字段查询（Nginx JSON 日志）

```logql
# 5xx 错误日志（按状态码字段过滤）
{logtype="access"} | json | status = "500"

# 4xx 与 5xx
{logtype="access"} | json | status =~ "4[0-9]{2}|5[0-9]{2}"

# 慢接口：请求耗时 > 3 秒
{logtype="access"} | json | request_time > 3

# 指定接口 + 指定状态码
{logtype="access"} | json | request =~ "POST /api/v1/orders" | status = "500"

# 按客户端 IP 查某用户的所有访问
{logtype="access"} | json | remote_addr = "10.0.0.88"

# 上游响应超时（upstream_response_time 很大）
# 注：nginx.conf 里该字段输出为字符串（无上游时为 "-"），数值比较需 | unwrap 转换；
#     本项目示例容器无上游，此查询用于演示字段写法。
{logtype="access"} | json | upstream_response_time != "" | upstream_response_time > 5
```

### 4.3 聚合统计（错误率 / 频率）

```logql
# 最近 15 分钟 5xx 错误数（按容器分组）
sum by (container) (count_over_time({job="docker"} |= "status=5" [15m]))

# Nginx 5xx 数量（基于 JSON 字段）
sum by (status) (count_over_time({logtype="access"} | json | status =~ "5[0-9]{2}" [15m]))

# 每秒错误率（rate）
sum by (container) (rate({stream="stderr"}[5m]))

# Nginx 各状态码占比（按 status 分组计数）
topk(10, sum by (status) (count_over_time({logtype="access"} | json [1h])))
```

## 五、企业实战排查场景

### 场景 1：排查接口 500 错误

> 背景：线上 `POST /api/v1/orders` 接口出现大量 500，需快速定位是哪个容器、报什么错。

```logql
# ① 先按业务接口定位 Nginx 层 500（确认入口是否就收到 500）
{logtype="access"} | json | request =~ "POST /api/v1/orders" | status = "500"

# ② 切到后端业务容器（假设订单服务容器名为 order-service），查同一时段日志
{container="order-service"} |= "ERROR" |= "api/v1/orders"

# ③ 若后端打的是异常堆栈，用正则抓关键字（超时/空指针/连接拒绝）
{container="order-service"} |~ "Exception|ERROR|Caused by"

# ④ 拉长时间窗确认是偶发还是持续：查最近 30 分钟 500 频率
sum by (container) (count_over_time({logtype="access"} | json | request =~ "POST /api/v1/orders" | status = "500" [5m]))
```

> 结论输出：Nginx 层记录 500 的时间点 → 后端容器同一时间点的异常堆栈 → 定位到具体代码/上游依赖。

### 场景 2：查询异常访问（安全 / 合规排查）

> 背景：怀疑有爬虫或恶意扫描，需找出高频访问 IP、非正常 User-Agent。

```logql
# ① 找出最近 1 小时访问最频繁的 10 个 IP（可能是扫描/爬虫）
topk(10, sum by (remote_addr) (count_over_time({logtype="access"} | json [1h])))

# ② 单 IP 全量访问记录
{logtype="access"} | json | remote_addr = "1.2.3.4"

# ③ 非浏览器 UA（空 UA 或脚本 UA，常是爬虫）
count_over_time({logtype="access"} | json | http_user_agent = "" [1h])
{logtype="access"} | json | http_user_agent =~ "(python-requests|curl|Go-http-client|Scrapy)"

# ④ 异常路径探测（访问不存在路径 / 常见漏洞路径）
{logtype="access"} | json | request =~ "(\.env|\.git|admin|phpmyadmin|/actuator|/api-docs)"

# ⑤ 某个路径的 401/403（疑似暴力破解 / 越权试探）
{logtype="access"} | json | status =~ "401|403" | remote_addr = "1.2.3.4"
```

### 场景 3：定位服务故障时间点

> 背景：用户反馈服务不可用，需确认故障开始/恢复的时间，与指标联动复盘。

```logql
# ① 先看容器 stderr（应用崩溃/启动失败最直接）
{stream="stderr"} |~ "ERROR|FATAL|panic|OutOfMemory"

# ② 锁定业务容器后，看 ERROR 级别时间分布（找出故障窗口起点）
count_over_time({container="order-service"} |= "ERROR" [5m])

# ③ 结合 Prometheus 指标确认：同一时间窗内容器重启次数
#    （Grafana 切到 Prometheus 数据源执行）
#    changes(container_start_time_seconds{name!=""}[15m])   # 与 container_alerts.yml 的 ContainerRestarting 同口径
#    # 容器 CPU / 内存：
#    sum(rate(container_cpu_usage_seconds_total{container="order-service"}[5m]))

# ④ 把 Grafana 时间范围切到故障窗口前后各 10 分钟，翻完整日志上下文
#    （LogQL 不支持 __timestamp__ 行过滤，时间窗由界面时间选择器控制）
{container="order-service"} != "healthcheck"
```

> 结论输出：故障起点（stderr 首个 ERROR 时间）→ 故障期间日志模式（反复重启/依赖超时）→ 结合 CPU/内存指标确定根因方向。

---

## 六、常用运维命令

```bash
# 查看日志组件状态
docker compose ps loki promtail

# 查看 Promtail 采集日志（排障首选）
docker compose logs -f promtail

# 查看 Loki 运行日志
docker compose logs -f loki

# Loki 就绪探活
curl -sf http://localhost:3100/ready && echo "Loki OK"

# Promtail 状态页（Targets：采集进度）
curl -sf http://localhost:9080/targets | head

# 校验配置语法（本地无 docker 时可用镜像内二进制校验）
docker compose exec promtail promtail -config.file=/etc/promtail/config.yml -dry-run 2>&1 | head
```

## 七、与指标监控的联动

日志（LogQL）定位"是什么/发生在哪"，指标（PromQL）定位"有多严重/持续多久"：

| 问题 | 日志视角（Loki） | 指标视角（Prometheus） |
|---|---|---|
| 接口 500 | `{logtype="access"} \| json \| status = "500"` | `sum(rate(nginx_http_requests_total{status=~"5.."}[5m]))`（需 Nginx 指标导出器，本项目未接） |
| 容器异常重启 | `{stream="stderr"}` | `container_restart_count` / `up` |
| 服务不可用 | `{container="xxx"} \|= "ERROR"` | `up{job="xxx"}` / 探针 `probe_success` |
| 慢查询/慢接口 | `request_time > 3` | `histogram_quantile(0.99, rate(...))` |

> 排障口径：**指标看趋势与严重程度，日志看具体发生了什么**——先用 PromQL 缩小到服务与时间窗，再用 LogQL 落到具体日志行。
