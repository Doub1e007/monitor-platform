# Grafana Dashboard 设计文档

> 对应《基于 Docker 容器化的服务器监控与日志分析平台》第五阶段交付：Grafana 生产看板设计。
> 本阶段看板（JSON 已入库，由 Provisioning 自动加载）：

| 看板 | 文件 | uid |
|---|---|---|
| Linux 服务器监控 | `grafana/dashboards/linux-server-monitoring.json` | `linux-server-monitoring` |
| Docker 容器监控 | `grafana/dashboards/docker-container-monitoring.json` | `docker-container-monitoring` |
| 监控总览（含 Loki 日志面板） | `grafana/dashboards/monitoring-overview.json` | `monitoring-overview` |

> 数据源引用统一使用固定 uid（`prometheus` / `loki`），任意环境 `docker compose up` 后开箱即用。总览看板同时引用 Prometheus 与 Loki 数据源，并包含一组 `{job="docker"}` 容器日志面板。

---

## 一、Dashboard 设计思路

### 1.1 总体设计原则

1. **一张看板一个对象域**：Dashboard 1 只展示宿主机（Linux）指标，Dashboard 2 只展示容器指标，职责单一，避免大杂烩。
2. **总览 → 下钻两级结构**：每个看板顶部放一行 **Stat 实时值**（当前 CPU/内存/磁盘/Load、容器状态），下方按指标维度分 **Row 分组**展示趋势曲线，符合运维"先看全局、再定位问题"的工作习惯。
3. **指标口径与告警规则对齐**：看板里每个面板的 PromQL 与 `prometheus/rules/` 下的告警表达式保持同一口径，看到颜色变红 = 即将/正在触发对应告警，避免"看板数值和告警对不上"。
4. **多主机/多容器对比**：按 `instance` / `container` 标签分组展示，可横向对比；同时提供**模板变量下拉**按服务器/容器过滤。
5. **单位与阈值可读**：百分比统一 `percent`、字节统一 `bytes`、速率统一 `Bps`/`pps`；阈值用黄/红分级（与告警 severity 呼应）。

### 1.2 Dashboard 1：Linux 服务器监控（Node Exporter，`node_*`）

| 分组 | 面板 | 设计目的 |
|---|---|---|
| 01 总览 | CPU 利用率 / 内存使用率 / 根分区磁盘使用率 / Load(相对核数) | 一眼看清"这台机器现在健康吗"，Stat 背景色随阈值变化 |
| 02 CPU | CPU 利用率趋势 / 各 CPU 核使用率 | 看趋势找毛刺；多核不均时可定位热点核 |
| 03 内存 | 内存使用量趋势(已用+总量) / 内存使用率趋势 | 用量与占比双视角，识别内存泄漏爬坡 |
| 04 磁盘空间 | 各挂载点磁盘使用率 | 排除 tmpfs/overlay 等虚拟文件系统，只看真实数据盘 |
| 05 磁盘 IO | 读写吞吐(B/s) / IOPS(次/s) / IO 使用率(设备繁忙度) | 吞吐、次数、繁忙度三视角定位 IO 瓶颈 |
| 06 网络流量 | 网络流量(B/s，收/发) / 包速率(pps) | 带宽与包量双维度；排除 loopback |
| 07 Load Average | Load 1/5/15 趋势 / Load÷核数 | 区分"过载"与"正常排队"，Load÷核数>1 即过载 |

### 1.3 Dashboard 2：Docker 容器监控（cAdvisor，`container_*`）

| 分组 | 面板 | 设计目的 |
|---|---|---|
| 01 容器总览 | 容器 CPU 使用率(占1核%) / 容器内存使用率(相对限额%) / 容器运行状态 / 距上次可见 | 顶部一排 stat 快速发现"哪个容器最吃资源、哪个容器挂了" |
| 02 容器 CPU | CPU 使用率趋势 / CPU 使用量(核) | 占核%与绝对核数两个口径（未设 limit 时以核数更准） |
| 03 容器内存 | 内存使用量(bytes) / 内存使用率(相对限额%) | 识别内存黑洞与 OOM 风险容器 |
| 04 容器网络 | 网络接收速率 / 网络发送速率 | 按容器聚合的进出流量 |
| 05 容器运行状态 | 距上次可见(s) / 15分钟重启次数 | 判断容器停止 / CrashLoopBackOff |

> **cAdvisor 标签说明**：本平台在 `prometheus.yml` 用 `metric_relabel_configs` 把 compose 服务名复制为 `container` 标签，看板统一用 `container` 定位容器（比默认 name 更稳定、可读）。

---

## 二、使用的 PromQL

### 2.1 Dashboard 1（Linux 服务器，Node Exporter）

> 说明：为便于阅读，2.1 / 2.2 的示例省略了模板变量过滤；仓库里的看板 JSON 在每个
> 指标上都带 `{instance=~"$instance"}` / `{container=~"$container"}`，随下拉框联动。

```promql
# ===== CPU 利用率 =====
# 总利用率（5m 平均）
100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)
# 各核利用率
100 - (avg by (instance, cpu) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)

# ===== 内存使用率 / 用量 =====
(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100
node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes   # 已用 bytes

# ===== 磁盘空间（排除虚拟/只读文件系统）=====
100 - ((node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"} * 100)
       / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|iso9660"})
# 只看根分区：在表达式中追加 , mountpoint="/"

# ===== 磁盘 IO =====
rate(node_disk_read_bytes_total{device!~"loop.*|ram.*"}[5m])     # 读吞吐 B/s
rate(node_disk_written_bytes_total{device!~"loop.*|ram.*"}[5m])  # 写吞吐 B/s
rate(node_disk_reads_completed_total{device!~"loop.*|ram.*"}[5m]) # 读 IOPS
rate(node_disk_writes_completed_total{device!~"loop.*|ram.*"}[5m])# 写 IOPS
rate(node_disk_io_time_seconds_total{device!~"loop.*|ram.*"}[5m]) * 100  # IO 使用率%

# ===== 网络流量 =====
rate(node_network_receive_bytes_total{device!~"lo"}[5m])   # 接收 B/s
rate(node_network_transmit_bytes_total{device!~"lo"}[5m])  # 发送 B/s
rate(node_network_receive_packets_total{device!~"lo"}[5m]) # 收包 pps
rate(node_network_transmit_packets_total{device!~"lo"}[5m])# 发包 pps

# ===== Load Average =====
node_load1 / node_load5 / node_load15                      # 绝对负载
node_load1 / count without (cpu, mode) (node_cpu_seconds_total{mode="system"})  # 相对核数
```

### 2.2 Dashboard 2（Docker 容器，cAdvisor）

```promql
# ===== 容器 CPU =====
sum by (container, instance) (rate(container_cpu_usage_seconds_total{name!=""}[5m])) * 100  # 占 1 核 %
sum by (container, instance) (rate(container_cpu_usage_seconds_total{name!=""}[5m]))       # 核数

# ===== 容器内存 =====
sum by (container, instance) (container_memory_usage_bytes{name!=""})                        # 使用量
(sum by (container, instance) (container_memory_usage_bytes{name!=""})
 / sum by (container, instance) (container_spec_memory_limit_bytes{name!=""} > 0)) * 100   # 使用率%（排除无限额容器）

# ===== 容器网络 =====
sum by (container, instance) (rate(container_network_receive_bytes_total{name!=""}[5m]))  # 接收 B/s
sum by (container, instance) (rate(container_network_transmit_bytes_total{name!=""}[5m])) # 发送 B/s

# ===== 容器运行状态 =====
time() - container_last_seen{name!=""}                                  # 距上次可见 s（>60 停止）
sum by (container, instance) (changes(container_start_time_seconds{name!=""}[15m]))  # 15m 重启次数
count by (container, instance) (container_last_seen{name!=""})          # 可见即运行（Stat 状态）
```

---

## 三、Grafana Panel 配置方法

### 3.1 本项目的配置方式（配置即代码）

看板以 JSON 入库，Grafana 通过 Provisioning 自动加载（`grafana/provisioning/dashboards/dashboards.yml`，每 30s 扫描一次目录，支持热更新）。**无需在 UI 手工创建**，流程：

```bash
cd monitoring-platform
git pull origin main            # 拉取新看板 JSON
docker compose up -d --force-recreate grafana   # 让 provisioning 生效
# 打开 Grafana → Dashboards → Monitoring 文件夹 → 三个看板
```

> 若以后在 UI 手工微调面板，`allowUiUpdates: true` 会把改动写回 Grafana 数据库；想同步回 Git 时导出 JSON 覆盖仓库文件即可。

### 3.2 手工创建 Panel 的方法

**Step 1 新建看板**：Grafana → Dashboards → New → New dashboard → Add visualization。

**Step 2 选数据源**：查询编辑器顶部选择 **Prometheus**（本平台固定 uid `prometheus`）。

**Step 3 填写 PromQL**：在 Query 框粘贴上面的表达式，`Legend format` 填 `{{instance}}` / `{{container}}` 用于图例显示。

**Step 4 选可视化类型（面板核心）**：

| 指标 | 推荐 Panel 类型 | 关键配置 |
|---|---|---|
| 当前 CPU/内存/磁盘/Load 值 | **Stat** | Color scheme → thresholds（绿/黄/红）；Graph mode → area 显示微趋势 |
| 各主机/容器实时状态 | **Stat** | 用 value mappings 把 0/1 映射为"已停止/运行中" |
| 各类趋势曲线 | **Time series** | Legend 显示 max/mean；Tooltip 多序列 |
| 容器状态/告警汇总（可选） | **Table** | 配合 `time() - container_last_seen` 排序找异常 |

**Step 5 单位与阈值**：Field → Unit 选择 `percent` / `bytes` / `Bps` / `s` / `short`；Thresholds 按 80%/90%（或 Load÷核数按 1.0）分级，与告警规则同口径。

**Step 6 加模板变量（下钻）**：看板 Settings → Variables → Add variable：
- Dashboard 1：`query = label_values(node_uname_info, instance)`，Name=`instance`，Multi=true
- Dashboard 2：`query = label_values(container_last_seen{name!=""}, container)`，Name=`container`
- 然后在每个面板 PromQL 前加过滤 `{instance=~"$instance"}` / `{container=~"$container"}`（本仓库 JSON 用 `$instance`、`$container` 变量，面板按变量过滤）。

**Step 7 布局分组**：用 **Row**（collapsed row）把同维度面板分组，大屏更清爽。

### 3.3 Panel 配置核对清单

- [ ] 数据源 uid 与 provisioning 一致（`prometheus`）
- [ ] 单位正确（percent/bytes/Bps/pps/s）
- [ ] 阈值与告警规则同口径
- [ ] `rate(...[5m])` 区间 ≥ 2×抓取间隔（15s×2）
- [ ] 排除噪声：磁盘 `loop.*|ram.*`、网络 `lo`、文件系统 `tmpfs|overlay`
- [ ] 模板变量 Multi + Include All，支持全选

---

## 四、监控体系说明

### 4.1 体系一句话概览

> 用 **Prometheus + Grafana + Node Exporter + cAdvisor** 通过 Docker Compose 搭建服务器与容器监控平台。主机侧用 Node Exporter 采集 CPU、内存、磁盘、IO、网络、Load 六类指标，容器侧用 cAdvisor 采集容器 CPU、内存、网络和运行状态。所有指标由 Prometheus 每 15s 拉取、存 TSDB，Grafana 用 Provisioning 自动加载两个生产看板——`Linux 服务器监控` 和 `Docker 容器监控`，每个看板按 **总览 Stat + 趋势 Time series** 两级组织，并配套了企业级告警规则。

### 4.2 分层讲解（体系拆解版）

| 层 | 组件 | 一句话说明 |
|---|---|---|
| 采集层 | Node Exporter:9100 / cAdvisor:8080 | 零侵入暴露 `/metrics`，Prometheus 主动拉取，天然安全 |
| 存储/计算层 | Prometheus:9090 | TSDB 时序存储 + PromQL 计算 + 告警规则评估 |
| 展示层 | Grafana:3000 | 多数据源统一可视化，Provisioning 配置即代码 |
| 告警层(后续) | Alertmanager | 基于规则的告警分级、分组、多渠道通知 |

### 4.3 常见设计问题

**Q1：为什么看板要分"总览 Stat + 趋势 Time series"两层？**
> 运维第一眼要看"现在有没有问题"，Stat 的阈值背景色（绿/黄/红）把异常直接标出来；确认有问题后再看趋势定位根因（比如是持续爬坡还是瞬时毛刺）。这也是告警规则里 `for: 10m` 防抖动的思想在可视化侧的延伸。

**Q2：CPU 利用率为什么用 `100 - idle` 而不是直接看某个 mode？**
> `node_cpu_seconds_total` 是**计数器**，必须用 `rate()` 转成速率；把所有 mode 加起来等于 1，所以 `100 - idle占比` 就是总利用率，且天然涵盖 user/system/iowait 等全部状态。看板与告警 `HostHighCpuUsage` 同口径，数值完全对得上。

**Q3：容器 CPU 为什么除以核数、内存为什么除以限额？**
> cAdvisor 的 CPU 指标是累计 CPU 时间（秒），`rate(...[5m])` 后单位是"核"——即容器平均占用多少个核，再 ×100 就是占 1 核的百分比。内存则与 `container_spec_memory_limit_bytes`（容器限额）比较得到使用率；**没设 limit 的容器该值等于宿主机内存**，所以看板同时给出"绝对使用量"作为第二视角。

**Q4：如何判断容器挂没挂？**
> cAdvisor 无法直接上报容器 state，业界通用做法是用 `container_last_seen`（最近可见时间戳）反推：`time() - container_last_seen > 60` 说明 Prometheus 已 60s 收不到该容器指标，即认为异常停止。注意该写法在容器停止约 5 分钟后会因时序 staleness 删除而"消失"，因此 `ContainerDown` 告警改用 `absent_over_time(container_last_seen{container="<服务名>"}[2m])`（序列消失后仍持续告警）；配合 `changes(container_start_time_seconds[15m]) > 2` 识别 CrashLoopBackOff。

**Q5：一套看板如何复用/扩展？**
> 通过模板变量 `$instance` / `$container` 做下钻；新增服务器只需在 `targets/node/hosts.yml` 加一行（file_sd_configs 动态发现），看板自动出现该主机；新增容器自动出现在容器看板。这就是"采集分散、存储集中、配置即代码"的可扩展性。

### 4.4 设计亮点

1. **口径一致性**：看板阈值 = 告警规则阈值，红色即告警，运维零学习成本。
2. **过滤噪声**：磁盘排除 `loop/ram`，网络排除 `lo`，文件系统排除 `tmpfs/overlay`——体现真实环境打磨经验。
3. **成本意识**：TSDB 保留 15 天、Loki 日志 14 天，监控数据"可再采集不强制备份"，按数据价值分级。
4. **演进路径**：cAdvisor → K8s kubelet 内置采集、PromQL 直接复用，本方案是"K8s 前的过渡形态"。

---

## 五、验证清单

```bash
# 1. JSON 合法性
python3 -c "import json; [json.load(open(f)) for f in ['grafana/dashboards/linux-server-monitoring.json','grafana/dashboards/docker-container-monitoring.json','grafana/dashboards/monitoring-overview.json']]; print('JSON OK')"

# 2. 重启 Grafana 使看板生效
docker compose up -d --force-recreate grafana

# 3. 确认看板已导入
docker compose logs grafana | grep -iE "dashboards|provision"

# 4. 浏览器验证
# http://<IP>:3000 → Dashboards → Monitoring → Linux 服务器监控 / Docker 容器监控 / 监控总览
# 面板出现真实曲线 = 链路通；Stat 随阈值变色 = 阈值配置生效
```
