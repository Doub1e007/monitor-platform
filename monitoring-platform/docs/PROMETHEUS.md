# Prometheus 监控配置与运维指南

> 对应《基于 Docker 容器化的服务器监控与日志分析平台》第四阶段交付：完善 Prometheus 监控功能。
> 本文面向企业运维人员，覆盖：配置文件、配置项逐条解释、Target 验证方法、常用 PromQL 查询。

---

## 一、采集架构总览

```
┌─────────────────────────── 被监控对象 ───────────────────────────┐
│  Linux 服务器（宿主机）            Docker 容器                    │
│   └─ node-exporter:9100            └─ cadvisor:8080              │
└───────────────┬────────────────────────────────┬─────────────────┘
                │  /metrics (HTTP)               │  /metrics (HTTP)
                ▼                                ▼
        ┌───────────────────────────────────────────────┐
        │  Prometheus :9090                             │
        │  · 定时抓取（scrape_interval=15s）            │
        │  · 规则评估（evaluation_interval=15s）        │
        │  · TSDB 存储（保留 15d）                      │
        │  · 告警规则（node_alerts / container_alerts） │
        └───────────────┬───────────────────────────────┘
                        │  PromQL 查询 / 数据源
                        ▼
                   Grafana :3000
```

| 采集对象 | 采集器 | 指标前缀 | 覆盖的监控项 |
|---|---|---|---|
| Linux 服务器 | Node Exporter | `node_*` | CPU、内存、磁盘空间、磁盘IO、网络流量、系统负载 |
| Docker 容器 | cAdvisor | `container_*` | 容器CPU、容器内存、容器运行状态 |

---

## 二、配置文件

### 2.1 `prometheus/prometheus.yml`（Prometheus 主配置）

```yaml
global:
  scrape_interval: 15s
  evaluation_interval: 15s
  scrape_timeout: 10s
  external_labels:
    env: 'monitoring'

rule_files:
  - /etc/prometheus/rules/*.yml

scrape_configs:
  - job_name: 'prometheus'
    static_configs:
      - targets: ['localhost:9090']
        labels:
          env: 'monitoring'

  - job_name: 'node-exporter'
    file_sd_configs:
      - files:
          - /etc/prometheus/targets/node/*.yml
          - /etc/prometheus/targets/node/managed.json
        refresh_interval: 30s

  - job_name: 'cadvisor'
    file_sd_configs:
      - files:
          - /etc/prometheus/targets/cadvisor/*.yml
          - /etc/prometheus/targets/cadvisor/managed.json
        refresh_interval: 30s
    metric_relabel_configs:
      - source_labels: [container_label_com_docker_compose_service]
        regex: '(.+)'
        target_label: container
        replacement: '$1'
        action: replace
```

> 说明：上表只展示到 `scrape_configs`；`prometheus.yml` 末尾还有 `alerting` 段用于对接 Alertmanager（:9093），逐项说明与测试方式见 [ALERTMANAGER.md](ALERTMANAGER.md)。

### 2.2 主机与容器清单

见[统一接入](FLEET.md)。以上配置和下方规则仅展示原理，勿覆盖[实际配置](../prometheus/prometheus.yml)或生成的 `managed.json`。

### 2.3 平台与业务目标

`inventory` 抓取清单和备份指标；`platform` 抓取各组件自身的指标；`business-http` 通过 Blackbox 探测[业务目标](../prometheus/targets/business.json)。查询 `probe_success` 判断业务结果，不能只看 `up`。

### 2.4 `prometheus/rules/node_alerts.yml`（服务器告警规则）

```yaml
groups:
  - name: node_alerts
    rules:
      # 主机宕机
      - alert: HostDown
        expr: up{job="node-exporter"} == 0
        for: 1m
        labels: { severity: critical }
        annotations:
          summary: '主机 {{ $labels.instance }} 不可达'
          description: 'Prometheus 已连续 1 分钟无法抓取 {{ $labels.instance }} 的指标。'

      # CPU 使用率过高（>90% 持续 5 分钟，需求对齐）
      - alert: HostHighCpuUsage
        expr: 100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100) > 90
        for: 5m
        labels: { severity: warning }
        annotations:
          summary: '主机 {{ $labels.instance }} CPU 使用率超过 90%'
          description: '{{ $labels.instance }} CPU 使用率已持续 5 分钟超过 90%，当前 {{ printf "%.1f" $value }}%。'

      # 内存使用率过高（>85%，需求对齐）
      - alert: HostHighMemoryUsage
        expr: (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100 > 85
        for: 5m
        labels: { severity: warning }
        annotations:
          summary: '主机 {{ $labels.instance }} 内存使用率超过 85%'
          description: '{{ $labels.instance }} 内存使用率已持续 5 分钟超过 85%，当前 {{ printf "%.1f" $value }}%。'

      # 磁盘剩余空间不足（<10%，需求对齐）
      - alert: HostDiskSpaceLow
        expr: (node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"} / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"}) * 100 < 10
        for: 5m
        labels: { severity: warning }
        annotations:
          summary: '{{ $labels.mountpoint }} 磁盘剩余空间不足 10%'
          description: '{{ $labels.instance }} 挂载点 {{ $labels.mountpoint }} 剩余空间已不足 10%，当前仅剩 {{ printf "%.1f" $value }}%，请清理或扩容。'

      # 磁盘剩余空间严重不足（<5%）
      - alert: HostDiskSpaceCritical
        expr: (node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"} / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"}) * 100 < 5
        for: 5m
        labels: { severity: critical }
        annotations:
          summary: '{{ $labels.mountpoint }} 磁盘剩余空间严重不足'
          description: '{{ $labels.instance }} 挂载点 {{ $labels.mountpoint }} 剩余空间已不足 5%，当前仅剩 {{ printf "%.1f" $value }}%，请立即清理或扩容。'

      # 磁盘写 IO 过高
      - alert: HostHighDiskIoWrite
        expr: rate(node_disk_writes_completed_total{device!~"loop.*|ram.*"}[5m]) > 500
        for: 10m
        labels: { severity: warning }
        annotations:
          summary: '{{ $labels.instance }} 磁盘写 IO 过高'

      # 系统负载过高（load1 > CPU 核数）
      - alert: HostHighLoadAverage
        # count without (cpu, mode) 保留 instance/job/env/role/region，
        # 与 node_load1 标签集一致；count by (instance) 只剩 instance，
        # 向量匹配失败会导致规则永不触发。
        expr: node_load1 > count without (cpu, mode) (node_cpu_seconds_total{mode="system"})
        for: 10m
        labels: { severity: warning }
        annotations:
          summary: '{{ $labels.instance }} 系统负载过高'

      # 磁盘预计 4 小时内写满
      - alert: HostDiskWillFillIn4h
        expr: predict_linear(node_filesystem_free_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"}[1h], 4*3600) < 0
        for: 15m
        labels: { severity: critical }
        annotations:
          summary: '{{ $labels.mountpoint }} 预计 4 小时内写满'
```

### 2.5 `prometheus/rules/container_alerts.yml`（容器告警规则）

```yaml
groups:
  - name: container_alerts
    rules:
      # 容器 CPU 使用率过高
      - alert: ContainerHighCpuUsage
        expr: sum by (container, instance) (rate(container_cpu_usage_seconds_total{name!=""}[5m])) > 0.8
        for: 10m
        labels: { severity: warning }
        annotations:
          summary: '容器 {{ $labels.container }} CPU 使用率过高'

      # 容器内存使用率过高（>90%）
      - alert: ContainerHighMemoryUsage
        # 只统计有内存限额的容器：无限额时 limit 为 0（或极大值），
        # 0 作分母会得到 +Inf，对所有未设 mem_limit 的容器持续误报。
        expr: (sum by (container, instance) (container_memory_usage_bytes{name!=""}) / sum by (container, instance) (container_spec_memory_limit_bytes{name!=""} > 0)) * 100 > 90
        for: 10m
        labels: { severity: warning }
        annotations:
          summary: '容器 {{ $labels.container }} 内存使用率过高'

      - alert: ContainerDown
        expr: |
          (max without(job, instance) (inventory_service_expected{job="inventory"})
            unless on(hostname, container) container_last_seen{job="cadvisor",container!=""})
          and on(hostname) (up{job="cadvisor"} == 1)
          and on(hostname) container_last_seen{job="cadvisor",container!=""}
        for: 2m
        labels: { severity: critical }
        annotations:
          summary: '{{ $labels.hostname }} 缺少服务 {{ $labels.container }}'

      # 容器监控采集组件不可用（与 ContainerDown 兜底条件配套）
      - alert: CadvisorDown
        expr: up{job="cadvisor"} == 0
        for: 1m
        labels: { severity: critical }
        annotations:
          summary: '容器监控采集组件 cAdvisor 不可用'

      # 容器反复重启（CrashLoopBackOff）
      - alert: ContainerRestarting
        expr: changes(container_start_time_seconds{name!=""}[15m]) > 2
        for: 5m
        labels: { severity: warning }
        annotations:
          summary: '容器 {{ $labels.name }} 反复重启'
```

---

## 三、每个配置项解释

### 3.1 global（全局配置）

| 配置项 | 含义 | 企业实践建议 |
|---|---|---|
| `scrape_interval` | 全局抓取间隔，多久向 Target 拉一次指标 | 默认 15s；主机量大可调 30s~60s 减负 |
| `evaluation_interval` | 告警规则评估间隔 | 与抓取间隔一致即可 |
| `scrape_timeout` | 单次抓取超时，**必须小于 scrape_interval** | 10s 常见 |
| `external_labels` | 附加到所有时序的外部标签 | 多环境/多集群标识，防止数据混淆 |

### 3.2 rule_files（告警规则文件）

| 配置项 | 含义 |
|---|---|
| `/etc/prometheus/rules/*.yml` | glob 通配加载目录下所有规则文件，容器内路径与 compose 挂载对应 |

### 3.3 scrape_configs（抓取配置）

| 配置项 | 含义 | 本平台用法 |
|---|---|---|
| `job_name` | 任务名，也是时序上的 `job` 标签 | 按采集对象拆分：prometheus / node-exporter / cadvisor |
| `static_configs` | 静态目标列表 | Prometheus 自监控使用 |
| `file_sd_configs` | 从文件动态加载目标（文件服务发现） | 服务器/主机清单，增删免重启 |
| `refresh_interval` | 重新读取目标文件的间隔 | 本项目设为 30s |
| `metric_relabel_configs` | 抓取后对指标做裁剪/标签改写 | cAdvisor 标签标准化：compose 服务名 → `container` |

### 3.4 rules 文件字段

| 字段 | 含义 | 示例 |
|---|---|---|
| `alert` | 告警规则名 | `HostHighCpuUsage` |
| `expr` | 触发表达式（PromQL） | `... > 85` |
| `for` | 持续时间，持续满足才触发 | `10m`（防抖动误报） |
| `labels.severity` | 告警级别 | warning / critical（供 Alertmanager 路由） |
| `annotations` | 告警标题与说明（模板变量 `{{ $labels.xxx }}`、`{{ $value }}`） | `summary` / `description` |

---

## 四、Prometheus Target 验证方法

### 4.1 配置校验（启动前）

```bash
# 校验 prometheus.yml 语法（容器内）
docker compose exec prometheus promtool check config /etc/prometheus/prometheus.yml

# 校验告警规则
docker compose exec prometheus promtool check rules /etc/prometheus/rules/node_alerts.yml
docker compose exec prometheus promtool check rules /etc/prometheus/rules/container_alerts.yml

# 校验编排配置
docker compose config -q && echo "compose config OK"
```

### 4.2 Web UI 验证（最常用）

1. 在中心机或通过本地端口转发打开 `http://127.0.0.1:9090/targets`
2. 应看到 3 个 job、每个 job 至少 1 个 Target：

| job | Target | 期望 State |
|---|---|---|
| `prometheus` | `localhost:9090` | UP |
| `node-exporter` | `node-exporter:9100` | UP |
| `cadvisor` | `cadvisor:8080` | UP |

> State 为 `UP` 表示抓取成功；`DOWN` 表示抓取失败（Endpoint 下拉可选展示 Down）。

### 4.3 API 验证（脚本/命令行）

```bash
# 1) 查看所有活跃 Target 的健康状态
curl -s 'http://localhost:9090/api/v1/targets' | jq '.data.activeTargets[] | {job: .labels.job, instance: .labels.instance, health}'

# 2) 查看抓取是否成功（lastError 为空则正常）
curl -s 'http://localhost:9090/api/v1/targets' | jq '.data.activeTargets[] | select(.health=="down") | {job, instance, lastError}'

# 3) 验证指标确实采集到（up 指标，值 1=正常 0=异常）
curl -s 'http://localhost:9090/api/v1/query?query=up' | jq '.data.result[] | {metric: .metric, value: .value}'
```

### 4.4 命令行直接探活采集器

```bash
curl -sf http://localhost:9100/metrics >/dev/null && echo "node-exporter OK"   # 服务器指标
curl -sf http://localhost:8080/metrics >/dev/null && echo "cadvisor OK"        # 容器指标
curl -sf http://localhost:9090/-/healthy && echo "prometheus OK"               # Prometheus 自身
```

### 4.5 排障速查

| 现象 | 排查步骤 |
|---|---|
| Target DOWN | ① 容器是否 running：`docker compose ps`；② 采集器日志：`docker compose logs -f node-exporter`；③ 网络：`docker compose exec prometheus wget -qO- http://node-exporter:9100/metrics` |
| 部分指标缺失 | 检查 `metric_relabel_configs` 是否误裁剪；cAdvisor 需 `privileged` 与 `/dev/kmsg` |
| 目标未出现在 Targets | 检查 `file_sd_configs` 的 targets 文件路径与 compose 挂载是否一致，改完等 `refresh_interval` 或热加载 |
| 配置改动不生效 | `curl -X POST http://localhost:9090/-/reload` 热加载，或 `docker compose restart prometheus` |

---

## 五、常用 PromQL 查询语句

### 5.1 Linux 服务器（Node Exporter）

```promql
# ===== CPU =====
# CPU 总使用率（5 分钟平均）
100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)
# 各 CPU 核使用率
100 - (avg by (instance, cpu) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)

# ===== 内存 =====
# 内存使用率
(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100
# 内存使用量（字节）
node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes
# 内存使用量（GiB）
(node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes) / 1024^3

# ===== 磁盘空间 =====
# 各挂载点使用率（排除虚拟文件系统）
100 - ((node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs"} * 100) / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs"})
# 根分区使用率
100 - ((node_filesystem_avail_bytes{mountpoint="/"} * 100) / node_filesystem_size_bytes{mountpoint="/"})

# ===== 磁盘 IO =====
# 每秒读/写字节数
rate(node_disk_read_bytes_total[5m])
rate(node_disk_written_bytes_total[5m])
# 每秒 IO 操作次数
rate(node_disk_reads_completed_total[5m])
rate(node_disk_writes_completed_total[5m])
# 磁盘 IO 使用率（基于设备平均活跃时间，0~1 区间）
rate(node_disk_io_time_seconds_total[5m])

# ===== 网络流量 =====
# 每秒入/出流量（字节/s）
rate(node_network_receive_bytes_total[5m])
rate(node_network_transmit_bytes_total[5m])
# 每秒入/出包数
rate(node_network_receive_packets_total[5m])
rate(node_network_transmit_packets_total[5m])

# ===== 系统负载 =====
node_load1      # 1 分钟平均负载
node_load5      # 5 分钟平均负载
node_load15     # 15 分钟平均负载
# 负载相对核数（>1 表示过载）
node_load1 / count without (cpu, mode) (node_cpu_seconds_total{mode="system"})
```

### 5.2 Docker 容器（cAdvisor）

```promql
# ===== 容器 CPU =====
# 各容器 CPU 使用率（占 1 核的百分比）
sum by (container, name) (rate(container_cpu_usage_seconds_total{name!=""}[5m])) * 100
# 全部容器 CPU 合计（核）
sum(rate(container_cpu_usage_seconds_total{name!=""}[5m]))

# ===== 容器内存 =====
# 各容器内存使用量（字节）
container_memory_usage_bytes{name!=""}
# 各容器内存使用率（相对限额）
(sum by (container, name) (container_memory_usage_bytes{name!=""}) / sum by (container, name) (container_spec_memory_limit_bytes{name!=""} > 0)) * 100
# 全部容器内存合计（GiB）
sum(container_memory_usage_bytes{name!=""}) / 1024^3

# ===== 容器网络 =====
# 各容器每秒入/出流量
rate(container_network_receive_bytes_total{name!=""}[5m])
rate(container_network_transmit_bytes_total{name!=""}[5m])

# ===== 容器运行状态 =====
# 最近可见时间（秒级时间戳），与当前时间差 > 60 表示容器停止
container_last_seen
time() - container_last_seen{name!=""}
# 按主机查询缺失的预期服务，采集器状态另查 up
inventory_service_expected{job="inventory"} unless on(hostname,container) container_last_seen{job="cadvisor"}
# 容器启动时间（用于判断重启）
container_start_time_seconds{name!=""}
# 15 分钟内容器启动次数（>2 次为反复重启）
changes(container_start_time_seconds{name!=""}[15m])
```

### 5.3 平台自身

```promql
# 各采集任务健康状态（1=正常）
up
# Prometheus 实际抓取间隔（对比 global.scrape_interval 是否发生抖动）
prometheus_target_interval_length_seconds{quantile="0.99"}
# Prometheus 当前时序数量（判断存储规模）
prometheus_tsdb_head_series
# Prometheus HTTP 请求速率
rate(prometheus_http_requests_total[5m])
# Prometheus 自身内存占用
process_resident_memory_bytes
```

### 5.4 企业常用的"下钻"技巧

| 目标 | PromQL 写法 |
|---|---|
| 只看某台服务器 | `{instance="node-exporter:9100"}` 或 `up{job="node-exporter", instance="..."}` |
| 只看某个业务容器 | `{container="prometheus"}` |
| 按环境过滤 | `{env="monitoring"}`（external_labels / targets 标签） |
| 环比对比 | `rate(x[5m]) - rate(x[5m] offset 1d)` |
| 多个指标组合 | `vector(100) - (node_memory_* ...)` |

---

## 六、启动与验证清单

```bash
cd monitoring-platform
cp .env.example .env            # 按需修改 Grafana 密码
docker compose up -d            # 启动全部服务

# 1. 探活
docker compose ps
curl -sf http://localhost:9090/-/healthy && echo "Prometheus OK"
curl -sf http://localhost:9100/metrics >/dev/null && echo "NodeExporter OK"
curl -sf http://localhost:8080/metrics >/dev/null && echo "cAdvisor OK"

# 2. Targets 全 UP
curl -s 'http://localhost:9090/api/v1/targets' | jq '.data.activeTargets[] | {job: .labels.job, health}'

# 3. 验证指标
curl -s 'http://localhost:9090/api/v1/query?query=up' | jq '.data.result[] | {metric: .metric, value: .value}'

# 4. 查看告警规则状态（应能看到规则列表）
curl -s 'http://localhost:9090/api/v1/rules' | jq '.data.groups[].name'

# 5. Grafana 打开看板
# http://127.0.0.1:3000  →  监控平台总览
```

---

## 七、下一步

核对采集目标后，进入[看板设计](GRAFANA_DASHBOARDS.md)、[日志链路](LOGGING.md)和[告警通知](ALERTMANAGER.md)。
