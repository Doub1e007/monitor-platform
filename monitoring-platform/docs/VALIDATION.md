# 运维复盘修复与验收记录 · 2026-12-28

[文档导航](../../README.md#文档导航) · [值班台](DESK.md) · [上线及回退条件](RELIABILITY.md) · [上一轮 P0 验收记录](P0-RETEST.md)

**结论：本地与隔离环境的回归通过，不代替实际生产验收。** 本次未在用户生产主机上部署、未切换流量，也未向真实企业渠道发送告警。本文记录的是当前工作区，不是远程仓库发布记录。

## 按优先级复核

| 风险 | 本轮改动 | 通过标准和结果 |
| --- | --- | --- |
| P0 心跳误报 | 按 JSON 解析、连续失败阈值、通知成功才更新状态 | 紧凑和带空格 JSON 均通过；503 连续失败、重复抑制、恢复、真实 Watchdog 过期通过 |
| P0 严重告警漏发 | 同组告警先持久化；主渠道失败改投升级渠道；重启后继续投递 | 主备失败、重启、恢复撤销旧重试、慢响应不阻塞指标、演示接手不抑制正式通知均通过 |
| P0 整机单点 | 独立观测与独立通知，配套离线恢复 | 停止模拟中心，外部仍能探测业务，故障和恢复均送达测试接收器；没有自动切换历史数据库 |
| P0 备份缺失 | 六类持久卷、日周月报告、摘要校验、恢复前拒绝覆盖 | 临时卷放入不同内容，恢复后逐卷读取一致；损坏文件和已有目标被拒绝 |
| P0 生产误用 | 生产启动检查、回环绑定、真实入口、密码、主备渠道、备份时效 | 正反配置用例与部署失败返回非零通过；裸 Compose 不运行全部主机预检 |
| P1 业务缺采与巡检 | 独立预期基线、采样覆盖率、未知时间、任务运行状态 | 全天仅收到 4320/5760 条成功样本时，覆盖率 75%，未知 6 小时，不判定达标；采集中断仍生成报告 |
| P1 统一值班与事件 | Grafana 组织权限、队列、接手、处理记录、精确静默、报告和资产 | 使用真实临时 Grafana、Alertmanager、SQLite 验证，恢复后事件自动关闭；角色限制和重复确认另有测试 |
| P1 日志与中间件 | Alloy、远端心跳、文件和多行日志；七类中间件端点与规则 | 日志写入、旧文件位置迁移、重启续采通过；中间件用合成时序验证，未部署七套真实服务 |
| P1 发布失败 | 保存旧目录与实际镜像 ID，失败回滚并验收 | 在一次性 Compose 项目实际切换到新配置，主动令验收失败，回退后核对旧配置和镜像；非全量生产升级 |
| P2 运维治理 | 排班、角色、操作记录、维护窗口、依赖、变更历史、容量趋势、周期报告、受控重跑和 CI | 排班边界和冲突、资产预览/应用/回退、错项目依赖、跨年和闰月、报告缺失、限频和处置后复查均有覆盖。CI 文件已加入，未在远程执行 |

## 执行结果

Windows 主机，Python 3.11、Git Bash、Docker Desktop Linux 容器；容器内使用 Python 3.12。中心清单与 Compose 一致：11 个服务、6 个命名卷。

| 检查 | 结果 |
| --- | --- |
| Python | 38 项通过：部署与变更 12，巡检与周期报告 11，网关、心跳、权限及排班 15。其中心跳真实投递在 Linux 容器内运行，其余使用本机隔离环境 |
| Shell | 语法、部署失败、配置备份、模拟异地 SSH 失败与摘要损坏、目标防覆盖和恢复均通过。Windows 外部心跳测试替代了 `flock`，未验证 Linux 锁竞争 |
| 配置 | 中心及远端 Compose、清单、看板 JSON、Alloy、Alertmanager 均通过校验；Prometheus 5 个中心规则文件共 51 条规则，3 组时序测试通过，独立节点规则另计 |
| 桌面与手机布局 | 内置浏览器不可用，使用 Playwright 驱动本机无界面 Edge；1440×940、390×844 两种视口均通过，未出现页面异常、控制台错误或整页横向溢出。不是实体手机或多浏览器兼容认证 |
| 页面交互 | 登录 → 待接手事件 → 确认 → 添加记录 → 打开资产表单 → 查看日报 → 核对操作审计 → 退出。临时账号和模拟告警，无真实账号参与 |

## 如何复测

CI 的检查与演练任务固定使用 `ubuntu-24.04`，浏览器演练固定使用 Playwright `1.55.0`。不要单独将运行环境改为 `ubuntu-latest`：当其切换至 Ubuntu 26.04 时，该 Playwright 版本无法安装 Chromium。升级时需一起验证操作系统、Playwright 和浏览器依赖，并确认 `drill (console)` 实际完成浏览器交互测试，不能仅以 npm 安装成功作为验收依据。

以下命令在 `monitoring-platform/` 下运行。完整网关套件需 `alertmanager` 可执行文件或设置 `ALERTMANAGER_BIN`。隔离 Docker 演练需 Python 3.11+、PyYAML、Compose v2、相关镜像和临时目录挂载权限。合并规则与浏览器测试的依赖及调用示例见 [GitHub Actions](../../.github/workflows/monitoring.yml)。

```bash
python3 -B deploy/inventory.py --check
python3 -B -m unittest discover -s deploy -b
python3 -B -m unittest discover -s inspection -b
python3 -B -m unittest discover -s trading -t . -b
python3 -B -m unittest discover -s webhook -b
bash tests/scripts.sh
docker compose --env-file .env.example config -q
docker run --rm --network none --entrypoint /bin/promtool -v "$PWD/prometheus:/etc/prometheus:ro" prom/prometheus:v2.53.1 check config /etc/prometheus/prometheus.yml
docker run --rm --network none --entrypoint /bin/promtool -v "$PWD/prometheus:/etc/prometheus:ro" prom/prometheus:v2.53.1 test rules /etc/prometheus/rules/tests/{container_alerts,operations,reliability}_test.yml
```

| 独立演练 | 验证内容 |
| --- | --- |
| `python3 -B tests/observer.py` | 中心模拟停机、业务探测不中断、独立故障和恢复通知 |
| `python3 -B tests/trading_lab.py` | 独立内部网络：模拟持仓不符，经 Prometheus、Alertmanager 写入演示网关，校验恢复为同一事件。见[交易演练](TRADING.md) |
| `python3 -B tests/stack.py` | 502、HTTP 200 错误正文、恢复、单路日志断流、另一路继续、告警解除 |
| `python3 -B tests/log_agent.py` | 测试令牌代理、主机标签、系统日志、多行应用日志、远端心跳、旧 Nginx 断点与重启续采 |
| `python3 -B tests/recovery.py` | 临时卷与日周月报告恢复、拒绝覆盖、损坏检测 |
| `python3 -B tests/rollout.py` | 只读单容器切换失败后回退、核对最终镜像 ID 和配置 |
| `OPS_BROWSER_TEST=1 python3 -B tests/console.py` | 真实账号与角色查询、Watchdog、精确静默、审计、变更只导出不发布、桌面和小屏交互；去掉变量仅跑接口 |

## 上线仍需确认

- 在目标 Linux 主机验证 Node Exporter、cAdvisor、Docker 日志服务发现和真实负载。演练用文件模拟 Docker 日志源，不读取本机 Docker Socket。旧 Nginx 文件断点验证不代表容器日志迁移无重放。
- 在不同故障域部署独立观测节点，核对真实外部路由、DNS、TLS 证书、企业主备通知签收与当班人。日志测试代理只验证令牌转发，没有实测生产证书和远端网络。
- 核对中间件导出器的实际指标名和单位，按业务容量调整阈值。声明的服务依赖不等于自动发现调用链，容量预测不等于资源承诺。
- 验证真实异地 SSH 传输、加密存储、保留策略，并用生产规模数据在干净主机试恢复。核对 Prometheus 历史查询、Loki 日志、Grafana、静默、事件和报告，记录恢复耗时及数据损失。
- 首次从旧版升级需手工迁移，必须停止旧采集器、保留原卷、核对资产、确认通知与回滚边界。未经审批不要直接在原目录覆盖升级。
