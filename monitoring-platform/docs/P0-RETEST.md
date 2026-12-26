# P0 修复复测 · 2026-12-26

基于 `6a02a43` 后的本地工作区。验收覆盖原四项 P0 和日志来源断流，不代表生产上线验收。执行目录为 `monitoring-platform`。

| 场景 | 复测结果 |
| --- | --- |
| 发布失败 | 模拟 Docker 启动成功、Prometheus 连续 30 次不可达，发布返回非零并列出 prometheus。就绪单测覆盖正常、主机离线、探测缺失、清单缺失、单路日志缺失。 |
| 配置灾备 | 本地打包、部分参数、模拟 SSH 失败、模拟传输损坏、恢复同步、丢失远端参数、保留最后成功时间、空目录恢复及损坏摘要拒绝恢复均通过。SSH/SCP 为本地替身，归档和 SHA-256 为真实执行。 |
| 业务可用性 | 隔离环境 Nginx 正常 → 502 → BusinessUnavailable 触发 → 200 错误正文仍失败 → 正确正文恢复并解除。SSL 到期和慢响应使用规则时序数据。 |
| 通知 | 真实 Alertmanager 心跳从 503 → 200 → 过期 503。本地 HTTP 接收端验证双团队分流、重复去重、确认、模拟时间推进后升级、恢复、日报及 HTTP 502 和业务错误码重试。未向真实企业机器人发送。 |
| 日志 | 使用真实 Promtail、Loki 和 Prometheus，Nginx 文件与网关标准输出同时可见；暂停标准输出转存后仅 Docker 来源告警，Nginx 心跳仍新鲜；恢复后告警解除。标准输出经隔离文件转存，未使用宿主机 Docker Socket。 |
| 回归 | 11 项 Python 测试通过；31 条规则语法及两组规则测试通过；两套 Compose、Alertmanager、主机清单和 9 个 Shell 脚本校验通过；独立 Grafana 导入 5 张看板，新看板 5 个面板。 |

## 复测入口

将对应版本 `alertmanager`、`amtool`、`promtool` 加入 PATH，或通过 `ALERTMANAGER_BIN` 指定心跳测试使用的可执行文件。集成测试另需 Docker Compose、PyYAML 和本地镜像。

```bash
python3 -B -m unittest discover -s inspection
python3 -B -m unittest discover -s deploy
python3 -B -m unittest discover -s webhook
bash tests/scripts.sh
promtool check config --syntax-only prometheus/prometheus.yml
promtool check rules prometheus/rules/*.yml
promtool test rules prometheus/rules/tests/*.yml
amtool check-config alertmanager/alertmanager.yml
python3 -B tests/stack.py
```

集成测试使用随机项目名和临时卷，缩短抓取和规则计算间隔，不更改告警持续时间。尚需在目标 Linux 环境验证真实多机 cAdvisor、Docker 服务发现、独立 HTTPS 入口、企业渠道和远端 SSH 恢复。上线步骤见 [运维手册](OPERATIONS.md)。
