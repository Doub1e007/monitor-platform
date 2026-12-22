# Alertmanager 告警通知（第七阶段）

> 对应《基于 Docker 容器化的服务器监控与日志分析平台》第七阶段交付：**告警通知能力**。
> 本文覆盖：Prometheus Rule 规则、Alertmanager 配置、告警流程、测试方法、企业生产告警处理流程。

---

## 一、告警需求与 Prometheus Rule 规则

本阶段实现 4 条核心告警，阈值与用户需求严格对齐：

| # | 告警 | 需求 | Rule 文件 | 规则名 |
|:-:|---|---|---|---|
| 1 | CPU 使用率 > 90% 持续 5 分钟 | `>90%` + `for: 5m` | `rules/node_alerts.yml` | `HostHighCpuUsage` |
| 2 | 内存使用率 > 85% | `>85%` | `rules/node_alerts.yml` | `HostHighMemoryUsage` |
| 3 | 磁盘剩余空间 < 10% | 剩余 <10% | `rules/node_alerts.yml` | `HostDiskSpaceLow` |
| 4 | Docker 容器停止运行 | 最近 2 分钟无指标 | `rules/container_alerts.yml` | `ContainerDown` |

### 1.1 主机告警（`prometheus/rules/node_alerts.yml`）

```yaml
# ① CPU 使用率 > 90% 持续 5 分钟
# 100 - idle 占比 = CPU 总使用率（rate 取 5 分钟平均，防瞬时抖动）
- alert: HostHighCpuUsage
  expr: 100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100) > 90
  for: 5m
  labels:
    severity: warning
  annotations:
    summary: '主机 {{ $labels.instance }} CPU 使用率超过 90%'
    description: '{{ $labels.instance }} CPU 使用率已持续 5 分钟超过 90%，当前 {{ printf "%.1f" $value }}%。'

# ② 内存使用率 > 85%
# 基于可用内存反算：1 - MemAvailable/MemTotal
- alert: HostHighMemoryUsage
  expr: (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100 > 85
  for: 5m
  labels:
    severity: warning
  annotations:
    summary: '主机 {{ $labels.instance }} 内存使用率超过 85%'
    description: '{{ $labels.instance }} 内存使用率已持续 5 分钟超过 85%，当前 {{ printf "%.1f" $value }}%。'

# ③ 磁盘剩余空间不足 10%
# 直接以"剩余空间 / 总空间 < 10%"判定，排除 tmpfs/overlay/squashfs 等虚拟文件系统
- alert: HostDiskSpaceLow
  expr: (node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"} / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"}) * 100 < 10
  for: 5m
  labels:
    severity: warning
  annotations:
    summary: '{{ $labels.mountpoint }} 磁盘剩余空间不足 10%'
    description: '{{ $labels.instance }} 挂载点 {{ $labels.mountpoint }} 剩余空间已不足 10%，当前仅剩 {{ printf "%.1f" $value }}%，请清理或扩容。'
```

### 1.2 容器告警（`prometheus/rules/container_alerts.yml`）

```yaml
# ④ Docker 容器停止运行（每个受监控容器一条，清单与 compose 服务名一致）
# 旧写法 (time() - container_last_seen{name!=""}) > 60 存在漏报：
#   容器停止后 cAdvisor 不再上报，序列约 5 分钟 staleness 后被 Prometheus 删除，
#   表达式变空 → 告警自动 resolved（服务仍停止却不再告警）。
# 新写法：absent_over_time 在序列消失后仍持续返回 1，直到容器恢复才 resolved；
#   and on() 兜底：仅当 cAdvisor 能看到至少一个具名容器时才评估，
#   cAdvisor 自身故障由 CadvisorDown 单独告警，避免连带告警风暴。
- alert: ContainerDown
  expr: absent_over_time(container_last_seen{container="nginx"}[2m]) and on() (count(container_last_seen{container!=""}) > 0)
  labels:
    severity: critical
    container: nginx
  annotations:
    summary: '容器 {{ $labels.container }} 已停止运行'
    description: '容器 {{ $labels.container }} 已超过 2 分钟未上报指标（cAdvisor 已不可见），可能已停止或崩溃，请检查容器状态与日志。'

# ④.1 容器监控采集组件不可用（与 ContainerDown 兜底条件配套）
- alert: CadvisorDown
  expr: up{job="cadvisor"} == 0
  for: 1m
  labels:
    severity: critical
  annotations:
    summary: '容器监控采集组件 cAdvisor 不可用'
```

> 规则要点：
> - `for: 5m` 表示**持续满足** 5 分钟才触发，CPU 瞬时飙高不会误报；
> - `labels.severity` 供 Alertmanager 按级别路由（warning / critical）；
> - `annotations` 支持模板变量 `{{ $labels.xxx }}`、`{{ $value }}`，通知中直接携带现场信息；
> - 规则文件由 `prometheus.yml` 的 `rule_files: - /etc/prometheus/rules/*.yml` 通配加载。

---

## 二、Alertmanager 配置

### 2.1 部署（`docker-compose.yml` 新增服务）

```yaml
alertmanager:
  image: prom/alertmanager:v0.27.0
  container_name: alertmanager
  restart: unless-stopped
  networks: [monitoring-net]
  ports:
    - "9093:9093"                    # Web UI / API
  volumes:
    - ./alertmanager/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro
    - ./alertmanager/templates:/etc/alertmanager/templates:ro
    - alertmanager-data:/alertmanager  # 静默/通知状态持久化
  command:
    - '--config.file=/etc/alertmanager/alertmanager.yml'
    - '--storage.path=/alertmanager'
    - '--web.external-url=${AM_EXTERNAL_URL:-http://localhost:9093}'
  extra_hosts:
    - "host.docker.internal:host-gateway"   # 保留：自定义通知网关在宿主机时可用
  depends_on:
    prometheus:
      condition: service_started
```

### 2.2 Prometheus 对接（`prometheus/prometheus.yml`）

```yaml
alerting:
  alertmanagers:
    - static_configs:
        - targets:
            - 'alertmanager:9093'    # Docker 网络内服务名
      timeout: 10s
```

### 2.3 路由与接收器（`alertmanager/alertmanager.yml` 核心段）

```yaml
global:
  # 邮件通知（示例，需替换为真实 SMTP 配置）
  smtp_smarthost: 'smtp.example.com:465'
  smtp_from: 'alertmanager@example.com'
  smtp_auth_username: 'alertmanager@example.com'
  smtp_auth_password: 'CHANGE_ME'
  smtp_require_tls: false
  # 注意：group_wait / group_interval / repeat_interval 属于 route，
  # 写在 global 段会导致 amtool check-config 校验失败。

route:
  receiver: 'webhook-default'                 # 兜底接收器（必填）
  group_by: ['alertname', 'instance', 'container']  # 分组键
  group_wait: 30s                             # 首批告警攒批等待
  group_interval: 5m                          # 同组新告警合并间隔
  repeat_interval: 4h                         # 未恢复告警的重复提醒间隔
  routes:
    # 关键告警（磁盘不足 / 容器停止）→ 邮件，continue 继续匹配后续路由
    - matchers: [alertname =~ "HostDiskSpace.*|ContainerDown"]
      receiver: 'email-ops'
      continue: true
    # 严重告警 → 高优渠道，continue 继续匹配分类路由
    - matchers: [severity = "critical"]
      receiver: 'webhook-critical'
      continue: true
    # 分类路由匹配后停止；未命中任何子路由的告警由根路由 webhook-default 兜底
    - matchers: [alertname =~ "Host.*"]
      receiver: 'webhook-host'
    - matchers: [alertname =~ "Container.*"]
      receiver: 'webhook-container'

receivers:
  # 本机演示：compose 内置 webhook-receiver 服务（webhook/server.py）接收通知，
  # 打印通知摘要到 stdout，由 Promtail 采集进 Loki（{container="webhook-receiver"}）
  - name: 'webhook-default'
    webhook_configs:
      - url: 'http://webhook-receiver:5001/alert'   # 通用告警网关（可替换为钉钉/企微/飞书）
        send_resolved: true                    # 恢复时也发通知
        # 注意：Alertmanager 0.27 的 webhook_config/http_config 均无 timeout 字段。
  - name: 'webhook-critical'
    webhook_configs:
      - url: 'http://webhook-receiver:5001/alert/critical'
        send_resolved: true
  - name: 'webhook-host'
    webhook_configs:
      - url: 'http://webhook-receiver:5001/alert/host'
        send_resolved: true
  - name: 'webhook-container'
    webhook_configs:
      - url: 'http://webhook-receiver:5001/alert/container'
        send_resolved: true
  - name: 'email-ops'
    email_configs:
      - to: 'ops@example.com'
        send_resolved: true
        headers:
          subject: '{{ template "alert.title" . }}'
        html: '{{ template "alert.content" . }}'
        text: '{{ template "alert.email.text" . }}'

# 抑制规则：主机宕机时抑制同实例所有 warning，避免告警风暴
inhibit_rules:
  - source_matchers:
      - alertname = "HostDown"
      - severity = "critical"
    target_matchers:
      - severity = "warning"
    equal: ['instance']
```

### 2.4 通知模板（`alertmanager/templates/alertmanager.tmpl`）

```tmpl
{{ define "alert.title" }}
[{{ if eq .Status "firing" }}告警{{ else }}恢复{{ end }}] {{ range .Alerts }}{{ .Labels.severity }}{{ end }} {{ .CommonLabels.alertname }} ({{ .CommonLabels.env }})
{{ end }}
{{ define "alert.content" }}
{{ range .Alerts }}
- 告警名称：{{ .Labels.alertname }}
  级别：{{ .Labels.severity }}
  实例：{{ .Labels.instance }}
  {{- if .Labels.container }} 容器：{{ .Labels.container }}{{ end }}
  {{- if .Labels.mountpoint }} 挂载点：{{ .Labels.mountpoint }}{{ end }}
  状态：{{ .Status }} / 详情：{{ .Annotations.description }}
{{ end }}
{{ end }}
{{ define "alert.email.text" }}
{{- if eq .Status "firing" -}}
【告警】{{ .CommonLabels.alertname }} | 级别={{ range .Alerts }}{{ .Labels.severity }}{{ end }} | 环境={{ .CommonLabels.env }} | 详情={{ range .Alerts }}{{ .Annotations.summary }}{{ end }}
{{- else -}}
【恢复】{{ .CommonLabels.alertname }} | 环境={{ .CommonLabels.env }} | 告警已于 {{ .EndsAt }} 恢复
{{- end -}}
{{ end }}
```

> **生产通知渠道替换**（把 `webhook_configs[].url` 换成对应机器人地址）：
>
> | 渠道 | 地址模板 |
> |---|---|
> | 钉钉 | `https://oapi.dingtalk.com/robot/send?access_token=<token>` |
> | 企业微信 | `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<key>` |
> | 飞书 | `https://open.feishu.cn/open-apis/bot/v2/hook/<hook>` |
> | 邮件 | `email_configs: - to: ops@example.com`（需配置真实 SMTP） |
>
> 企业通用做法：**Alertmanager → 统一 Webhook 网关（如 Alertmanager Webhook
> Translator / 自研适配器）→ 钉钉/企微/飞书**，通知格式与分派规则在网关统一收敛，避免每条接收器重复实现。
>
> 模板只被 `email_configs` 的 `headers.subject` / `html` / `text` 引用；Webhook 使用
> Alertmanager 内置 JSON payload（`alertmanager.tmpl` 中不再定义 webhook.message）。
>
> 本机演示默认使用 compose 内的 `webhook-receiver`（`webhook/server.py`，监听 :5001）接收告警：
> 通知摘要打印到容器 stdout，经 Promtail 进入 Loki，可查询 `{container="webhook-receiver"}` 验证送达。

---

## 三、告警流程

```
┌────────────┐   抓取    ┌──────────────┐   评估    ┌──────────────┐
│Node Exporter│ ───────▶ │  Prometheus  │ ───────▶ │  Rules 匹配  │
│  cAdvisor  │  /metrics │   (TSDB)     │ 15s 评估 │  产生告警     │
└────────────┘           └──────────────┘          └──────┬───────┘
                                                          │ HTTP 推送
                                                          ▼
┌────────────┐   路由/分组    ┌──────────────┐   渲染    ┌──────────────┐
│  通知渠道   │ ◀─── 去重/抑制 ─│ Alertmanager │ ◀─── 模板 ─│  firing 状态 │
│ 钉钉/企微/  │   静默/恢复    │    :9093     │          └──────────────┘
│ 飞书/邮件   │               └──────────────┘
└────────────┘
```

**分步说明：**

1. **采集**：Node Exporter（:9100）采集 Linux 服务器指标，cAdvisor（:8080）采集 Docker 容器指标，Prometheus 每 15s 拉取一次；
2. **评估**：Prometheus 按 `evaluation_interval: 15s` 评估 `rules/*.yml` 中的规则，`expr` 命中且 `for` 持续时间满足后，告警进入 `firing`（触发）状态；
3. **推送**：Prometheus 通过 `alerting.alertmanagers` 把 firing/resolved 告警推送给 Alertmanager（:9093）；
4. **处理**：Alertmanager 按 `route` 做**分组**（group_by 合并同类告警）→ **去重**（同指纹只发一次）→ **抑制**（critical 抑制 warning）→ **静默**（Silence 手动屏蔽已知问题）；
5. **通知**：命中接收器后，用模板渲染标题/正文，经 Webhook / 邮件发送到钉钉、企微、飞书或值班系统；
6. **恢复**：指标恢复正常后 Prometheus 推送 resolved，Alertmanager 发送"恢复"通知（`send_resolved: true`），值班人员可在 UI 确认闭环。

---

## 四、如何测试告警

### 4.1 配置校验（启动前）

```bash
# 校验 Alertmanager 配置
docker compose exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml

# 校验 Prometheus 配置与规则（promtool 为静态校验，无需 AM 已启动）
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec prometheus promtool check rules /etc/prometheus/rules/node_alerts.yml
docker compose exec prometheus promtool check rules /etc/prometheus/rules/container_alerts.yml

# 校验编排配置
docker compose config -q && echo "compose config OK"
```

### 4.2 组件状态验证

```bash
# Alertmanager 探活
curl -sf http://localhost:9093/-/healthy && echo "Alertmanager OK"
# Alertmanager 配置生效
curl -sf -X POST http://localhost:9093/-/reload

# Prometheus 已注册 Alertmanager
curl -s 'http://localhost:9090/api/v1/alertmanagers' | jq '.data.activeAlertmanagers'
# 预期输出包含 {"url":"http://alertmanager:9093/api/v2/alerts"}

# 查看当前告警规则状态
curl -s 'http://localhost:9090/api/v1/rules' | jq '.data.groups[].name'
# 预期：node_alerts / container_alerts

# 查看 Alertmanager 已收到的告警
curl -s 'http://localhost:9093/api/v2/alerts' | jq 'length'
```

### 4.3 主动注入告警（不破坏生产，最推荐）

**方法 A：直接 POST 一条测试告警到 Alertmanager**（验证路由/通知链路）：

```bash
# 显式给一个未来的 endsAt：不传时 AM 会按 resolve_timeout（默认 5m）很快把告警标记为过期
curl -X POST http://localhost:9093/api/v2/alerts \
  -H 'Content-Type: application/json' \
  -d '[
    {
      "labels": {
        "alertname": "TestAlert",
        "severity": "warning",
        "instance": "test-host-01",
        "env": "monitoring"
      },
      "annotations": {
        "summary": "这是一条测试告警",
        "description": "验证 Alertmanager 路由与通知是否正常"
      },
      "endsAt": "2099-01-01T00:00:00Z"
    }
  ]'
```

预期：`docker compose logs webhook-receiver` 约 30s（group_wait）后出现一条 TestAlert 通知日志，Grafana Loki 可查 `{container="webhook-receiver"}`；Alertmanager UI（:9093）出现该告警。替换为钉钉/企微机器人后即对应群消息。

**方法 B：用 `amtool` 本地触发**（不经过网络）：

```bash
# Alertmanager 0.27 的 amtool 必须显式给出 --alertmanager.url（容器内自身地址）
docker compose exec alertmanager amtool alert add alertname=TestAlert severity=warning instance=test-host-01 \
  --alertmanager.url=http://localhost:9093
docker compose exec alertmanager amtool alert query alertname=TestAlert \
  --alertmanager.url=http://localhost:9093          # 查看
```

> 注：amtool 0.27 只有 `alert add` / `alert query`，没有 `alert list`、`alert expire`；
> 要消掉测试告警用 POST 一条带过去 `endsAt` 的同标签告警，或等 `resolve_timeout` 自动过期。

### 4.4 通过 Prometheus 真实触发（端到端验证规则）

```bash
# ① 压高 CPU：用 stress 占满 CPU 5 分钟以上
docker run --rm --cpus=1 alpine sh -c 'while true; do :; done' &

# ② 观察 Prometheus 规则状态：约 5 分钟后 HostHighCpuUsage 变为 firing
curl -s 'http://localhost:9090/api/v1/rules' | jq '.data.groups[] | select(.name=="node_alerts") | .rules[] | select(.name=="HostHighCpuUsage") | {state, value}'

# ③ 查看 Alertmanager 收到的告警
curl -s 'http://localhost:9093/api/v2/alerts' | jq '.[] | {labels: .labels.alertname, status: .status.state}'

# ④ 停止 stress 后，观察规则恢复 pending/firing 消失、AM 收到 resolved
```

```bash
# 测试容器停止告警：停掉示例业务容器
docker compose stop nginx
# 约 2 分钟后 ContainerDown 触发（absent_over_time 2m 窗口），且会持续保持 firing
curl -s 'http://localhost:9093/api/v2/alerts' | jq '.[] | select(.labels.alertname=="ContainerDown")'
# 查看通知是否送达（webhook-receiver 日志 / Loki）
docker compose logs --tail=5 webhook-receiver
# 恢复
docker compose start nginx
```

### 4.5 测试告警抑制（可选）

```bash
# 同时触发 HostDown（critical）与内存高（warning）时，同实例的 warning 应被抑制
# 在 Alertmanager UI → Silences / Inhibited 中查看被抑制的告警
curl -s 'http://localhost:9093/api/v2/alerts' | jq '.[] | {name: .labels.alertname, status}'
```

---

## 五、企业生产环境中的告警处理流程

> **告警只是手段，闭环处理才是价值**。这里沿用 SRE 的经典
> **告警闭环五阶段**：发现 → 响应 → 定位 → 处置 → 复盘。

### 5.1 告警处理全流程（值班视角）

```
告警通知（钉钉/企微/电话）
      │
      ▼
① 确认接收（值班人 Acknowledge）
      │  在 Alertmanager UI / 值班系统中确认"已接单"
      ▼
② 评估影响（判断级别）
      │  critical：立即处理 / warning：评估后处理 / 已知问题：静默(Silence)
      ▼
③ 快速定位（Prometheus + Loki 双通道）
      │  指标：PromQL 看趋势 / 日志：LogQL 看上下文
      ▼
④ 处置恢复（止血 → 根治 → 验证）
      │  重启/回滚/扩容 → 修复根因 → 观察指标回落、告警 resolved
      ▼
⑤ 复盘改进（避免重复）
      填写故障报告：根因、处理过程、改进项（补监控/加自动化）
```

### 5.2 告警分级与响应时效（建议 SLA）

| 级别 | 典型场景 | 响应时效 | 通知方式 | 处理人 |
|---|---|---|---|---|
| **Critical（P1）** | 主机宕机、容器全部停止、磁盘将写满 | ≤ 5 分钟 | 电话 + 钉钉/企微 | 值班负责人 |
| **Warning（P2）** | CPU>90% 5min、内存>85%、磁盘剩余<10% | ≤ 30 分钟 | 钉钉/企微 | 当班运维 |
| **Info（P3）** | 负载偏高、IO 偏高 | 当天 | 邮件 | 按日巡检 |

### 5.3 典型故障演练场景

**场景：磁盘剩余空间不足 10%**

1. 收到 `HostDiskSpaceLow` 告警（含 mountpoint、剩余百分比）；
2. 登录服务器 `df -h` 确认挂载点，`du -sh /*` 定位大目录；
3. 常见根因：Docker 日志未清理 / 应用日志膨胀 / 临时文件堆积；
4. 止血：`docker system prune`、清理滚动日志；根治：配置日志轮转（logrotate）、日志接入 Loki 并缩短本地保留期；
5. 观察 `node_filesystem_avail_bytes` 指标回落，Alertmanager 收到 resolved 通知，闭环。

**场景：Docker 容器停止运行**

1. 收到 `ContainerDown`（critical）；
2. `docker compose ps` 查看状态，`docker logs <容器>` 看退出原因；
3. 判断 OOM / 配置错误 / 镜像问题；`docker stats` 确认资源；
4. 止血：`docker compose restart`；根治：修配置/加内存限制并重启；
5. 验证容器恢复采集，查看 Loki 中该容器日志确认无 ERROR，闭环。

### 5.4 告警治理（避免告警疲劳）

| 手段 | 说明 | 本平台落点 |
|---|---|---|
| **for 持续时间** | 指标持续满足才触发，防抖动 | 所有规则均有 `for` |
| **分组（group_by）** | 同类告警合并为一条通知 | `group_by: [alertname, instance, container]` |
| **抑制（inhibit_rules）** | 高等级告警抑制低等级同类 | 宕机时抑制同实例 warning |
| **静默（Silence）** | 已知问题/维护窗口手动屏蔽 | Alertmanager UI → New Silence |
| **分级路由** | 不同级别走不同渠道/时效 | severity 路由 + 接收器拆分 |
| **告警预算/收敛** | 对噪音告警定期复盘降噪 | 值班周报统计 top 告警 |

---

## 六、目录结构（本阶段新增/修改）

```
monitoring-platform/
├── docker-compose.yml                  # 新增 alertmanager 服务 + alertmanager-data 卷
├── .env.example                        # 新增 AM_EXTERNAL_URL
├── prometheus/
│   ├── prometheus.yml                  # 新增 alerting 段（对接 alertmanager:9093）
│   └── rules/
│       ├── node_alerts.yml             # 阈值对齐需求（CPU>90%/内存>85%/磁盘剩余<10%）
│       └── container_alerts.yml        # ContainerDown 容器停止告警
├── alertmanager/                       # 【新增】
│   ├── alertmanager.yml                # 路由 / 接收器 / 抑制 / 模板引用
│   └── templates/
│       └── alertmanager.tmpl           # 告警通知标题/正文模板
└── docs/
    └── ALERTMANAGER.md                 # 本文档（规则/配置/流程/测试/生产处理流程）
```

## 七、快速启动

```bash
cd monitoring-platform
cp .env.example .env        # 按需修改 SMTP / 机器人地址
docker compose up -d        # 自动拉起 alertmanager
docker compose ps           # 应看到 alertmanager 运行中

# 访问入口
# Alertmanager: http://<服务器IP>:9093
# Prometheus  → Status → Alertmanagers（应显示 alertmanager:9093 UP）
```

> 完整指标监控与日志分析文档见 [PROMETHEUS.md](PROMETHEUS.md) / [LOKI.md](LOKI.md)。
