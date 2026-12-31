# 第十一阶段：量化交易运维演练

[文档导航](../../README.md#文档导航) · [值班台](DESK.md) · [回归测试](VALIDATION.md)

本模块只回放虚拟账户的模拟数据。**不是实盘监控、开盘准入或交易风控系统。** 不读券商凭据，不调用交易接口，不下单、撤单、切主或修正持仓。样例日历、阈值、资金和报价都是测试数据，不对应任何交易所的正式规则。请勿传入客户资料或实盘流水。

## 先试一次故障

在 `monitoring-platform/` 目录运行。离线回放只需要 Python 3.8+ 标准库，不依赖 Docker、Grafana 或网络。

```bash
python3 -B -m trading --list
python3 -B -m trading --scenario position_break
python3 -B -m trading --scenario cancel_timeout
python3 -B -m trading --scenario healthy --strict
python3 -B -m trading --day 2026-12-30 --strict
```

也可使用 `bash deploy/monitor.sh trading` 加相同参数。`position_break` 中期初 5、撤单期间买入成交 3，内部与推算均为 8，模拟柜台为 10；巡检应显示 P0，**不能自动补单**。`cancel_timeout` 中回报还没有确认撤单，必须保留待确认状态。

登录值班台，点「交易演练」，选择故障。页面优先显示待核查项与建议，再列出正常项和不适用项。右侧展示原始事件；累计成交按成交编号去重。事件流冲突时只保留回报，不推断终态。「标准日巡检」是另一个独立的正常样例，点击时段可切换到对应快照，不会把当前故障场景计入标准日。「导出报告」下载的是当前单时点的**结果**，不是输入快照。

已有部署需要在审核过的新版本中同时发布 `webhook/`、`trading/` 和 Compose 文件，确保 `ops-console` 具备 `/platform/trading` 只读挂载并重建该服务。不要只更新网页文件。中心机不新增常驻交易进程；隔离告警演练按需运行。

## 如何解释结果

| 结论 | 含义 | `--strict` 退出码 |
| --- | --- | --- |
| `ok` | 当前阶段适用的检查通过，不是交易授权 | 0 |
| `closed` | 日历明确休市，未发现该窗口订单活动 | 0 |
| `p0` / `p1` | 有明确异常，报告保留其他未知项 | 1 |
| `unknown` | 无法可靠判断，如对账截面不同、关键字段缺失、日历未覆盖 | 2 |
| `skip` | 单项在该阶段不适用，不计作通过 | 不单独决定退出码 |

默认生成有效报告即返回 0，便于故障场景演示；输入或配置无效返回 2。多个结果并存时按 `p0`、`p1`、`unknown`、`ok` 排序。模拟回放以 `as_of` 为虚拟时钟，**不会**证明外部实时数据仍新鲜。

| 典型场景 | 预期核查 |
| --- | --- |
| `night`、`pause`、`closed`、`uncovered` | 跨自然日使用显式交易日；午间不检查行情年龄，但仍检查订单；缺日历不是休市 |
| `wrong_day`、`missing_subscription`、`gateway_down` | 区分已连接、已认证、已登录、交易日和订阅完整性 |
| `stale_quote`、`sequence_gap`、`slow_quote`、`book_mismatch` | 独立检测断流、序号、传输耗时和双源盘口差异；不可比较时给出未知 |
| `stalled`、`version_drift`、`dual_writer` | 心跳不能替代计算进度；对照版本和执行权，不自动接管 |
| `risk_down`、`risk_drift`、`clock_drift` | 核对独立风控状态与时钟；时钟异常时跨源耗时不能判通过 |
| `ack_timeout`、`duplicate_order`、`duplicate_fill`、`conflicting_fill` | 不重发未知订单；相同成交只计一次，冲突的同编号成交报错 |
| `fill_break`、`position_break`、`cash_break`、`stale_ledger` | 比较同一截面的委托、成交、净持仓和余额。截面过期时不把差异判成真实错账 |
| `outstanding`、`settlement_missing` | 盘后核对未完结委托和模拟结算标志 |

## 自定义本地回放

在 Linux 上用空的临时目录保存和编辑样例。不要将输入数据放在 `trading/` 下，该目录会被配置备份打包。若用 PowerShell，请确保输入为 UTF-8。

```bash
work=$(mktemp -d)
python3 -B -m trading --format snapshot > "$work/point.json"
python3 -B -m trading --input "$work/point.json" --profile trading/profile.json --calendar trading/calendar.json --format json --strict
python3 -B -m trading --day 2026-12-30 --format snapshot > "$work/day.json"
python3 -B -m trading --day 2026-12-30 --input "$work/day.json" --format json --strict
```

`--input` 为一个快照或整日快照数组，每个输入文件上限 4 MiB。值班台只允许读取内置场景，不接收上传或服务器路径。`--format metrics` 用于单时点检查，仅导出固定检查键与结果，不包含账户、订单、成交或指令编号。不要把模拟指标放入生产采集目录。

- [日历](../trading/calendar.json)：按时刻递增、不可重叠，每个窗口起始包含、结束不含。时间必须带 UTC 偏移；`day` 为该段对应的交易日。`closed` 的 `day` 设为 `null`。不推算节假日，不把没有配置的时段当成正常休市。
- [基线](../trading/profile.json)：单模拟账户、单标的、双行情源、单策略和唯一执行主体。`limits` 以毫秒或最小价位数表示。一个快照的 `scope` 对应一个账户、标的和交易日；不支持将不同账户流水混在一起。
- `feeds` 为每个来源的连接、订阅、最近源时间与接收时间、连续序号片段、整数盘口。`gateway`、`strategy`、`risk` 是观测字段，不是交易控制接口。
- `events` 是当日从头累计的顺序事件。`sent` 记录指令、买卖方向和正整数委托量；后续可有 `accepted`、`rejected`、`cancel_requested`、`cancel_rejected`、`fill`、`canceled`。成交数量和价格使用整数单位和整数价位。此模型不实现真实协议的改单、成交更正、多腿拆单等功能。
- `local` 与 `broker` 要有一致的 `as_of`、账户、标的和交易日。仅比较有符号净持仓与整数分余额，不推算真实保证金、手续费或今昨仓。原始输入必须由演练者保证完整。
- 整日模式以日历给出的每个窗口为单位，要求快照时间严格递增。跳过任一配置的时段会显示未知；前一时段的异常不会被最后一个正常时点覆盖。已记录事件不能在后续快照消失或改写，期初数量也不能改变。覆盖率仅表示有快照的时段数，不表示全天连续采集。

## 隔离验证告警和恢复

```bash
python3 -B -m unittest discover -s trading -t . -b
python3 -B tests/trading_lab.py
```

第二条命令需要 Docker Compose v2 和相应镜像。它创建随机项目名的[临时演练栈](../trading/lab/compose.yml)，不发布主机端口，网络为内部网络。模拟采集器持续暴露当前固定快照的指标，独立 Prometheus 和 Alertmanager 将异常送到 `NOTIFY_MODE=demo` 的网关。测试从持仓差异切换到正常，检查同一模拟事件由触发转为恢复，最后清理该测试项目。它不连接中心告警库、不测试真实企业通知，也不代表生产交易链路已验收。

真实接入前仍需由团队明确交易场所、柜台只读接口、序列与重连语义、正式交易日历、数据口径、限额审批、权限隔离、时钟精度和应急流程。任何实盘接入、执行权切换和紧急处置均不属于本模块。
