# 上线与故障处置

以下命令均在 `monitoring-platform` 目录执行。默认只探测 Compose 内的示例网站，通知为演示模式，异地备份未开启。不要把默认安装当作生产验收通过。

## 发布门禁

1. 先备份旧环境并准备回滚版本。检查 `.env`、`prometheus/inventory.json` 和 `prometheus/targets/business.json`，不要用示例清单覆盖已有主机。
2. 全新安装：`STRICT_MODE=1 bash deploy/deploy.sh`。生产模式禁止跳过预检。保留默认 Nginx 作为文件日志来源。已有版本先核对[采集器迁移](LOGGING.md)，兼容版本按[发布回滚与灾备](RELIABILITY.md)执行；不要在原版本目录直接替换代码。
3. 复核：`bash deploy/monitor.sh health --all`、`curl -f http://127.0.0.1:5001/heartbeat`、`python3 -B inspection/main.py --strict`。Watchdog 首次投递及日志心跳需要时间；全新环境缺少昨日数据时，日报应为未知而不是 100%。

部署要求 HTTP 就绪、Prometheus 查询、清单数量、主机及平台目标、业务探测指标均成功。普通模式对已被正确探测到的业务故障只警告，避免阻塞监控平台抢修。严格部署及 `health --all` 还要求业务成功、两路心跳不超过 120 秒。返回非零时先检查报错组件及其 `docker compose logs --tail=100 服务名`，不要自动切流。

## 业务入口

在 `prometheus/targets/business.json` 数组追加目标组，每个 URL 唯一，不要在 URL 内写入凭证。编辑后运行 `bash deploy/monitor.sh inventory` 同步基线，再用 `--check` 复核。目标约 30 秒自动刷新：

```json
{"targets":["https://app.example.invalid/health"],"labels":{"module":"http_2xx","env":"prod","team":"api","project":"shop","service":"checkout"}}
```

`http_2xx` 检查 HTTP 成功；需要正文校验时复制 `blackbox/config.yml` 的 `nginx_home` 模块，修改状态码和正则、更新目标组的 `module`，再重建 blackbox。探测失败持续 1 分钟、耗时超过 2 秒持续 5 分钟、证书不足 14 天持续 5 分钟分别告警。先查 Grafana「业务入口可用性」的状态码和耗时，再对照入口日志、上游及证书。日报昨日可用率按成功探测样本占比计算，缺采不等同于成功，不是完整 SLA。

需要外部用户视角时，在独立网络部署同版本 Blackbox 和相同模块，限制其访问范围，在 `prometheus/prometheus.yml` 将 `business-http` 的 `replacement: blackbox:9115` 替换为受控的远端地址，同时改用该节点能解析的目标地址，重载 Prometheus。不要把任意 URL 探测接口开放到公网。

## 通知与值班

默认 `demo` 在容器日志和事件库记录告警，不对外发送；日报投递会返回 503。生产请在受限的 `.env` 中配置以下项，替换所有示例地址，保留 JSON 外层单引号。真实地址不得提交，配置备份也应当作为敏感文件管理。

```dotenv
DEPLOY_ENV=production
NOTIFY_MODE=production
REMOTE_BACKUP_POLICY=required
DASHBOARD_URL=https://grafana.example.invalid/
RUNBOOK_URL=https://docs.example.invalid/operations
NOTIFY_ROUTES='{"default":{"url":"https://ops.example.invalid/events"},"prod/api":{"type":"wecom","url":"https://api.example.invalid/robot"},"escalation":{"url":"https://duty.example.invalid/escalate"}}'
```

通过发布脚本应用变更。当前班次优先，否则按 `env/team` 精确匹配，未命中转 `default`，报告固定走 `default`。生产必需 `default`、独立 `escalation` 和两个链接。[值班表与事件处置](DESK.md)。告警 annotations 的 `dashboard_url` 和 `runbook_url` 可覆盖默认值。Watchdog 单独送 `/heartbeat`。

- 默认 `json` 发送 `status/text/labels` 和告警事件 `id`；接收方应返回 2xx 且空正文、`{"ok":true}` 或 `{"status":"ok"}`。可选 `wecom`、`dingtalk` 使用文本消息并要求 `errcode=0`，`feishu` 要求 `code=0`。不支持额外签名的机器人请经企业内部适配网关转发。
- 告警先落库再投递。每轮每个渠道最多尝试 3 次，失败计入 `notification_failures_total`。严重告警主渠道失败立即尝试升级渠道；仍有待投递项时返回 503，网关重启后继续按 30–300 秒退避重试。恢复取消旧故障重试。相同事件同一状态成功后 5 分钟内去重；接收端仍须按事件 ID 和状态幂等处理。报告只同步推送，不进入告警队列。
- 值班人员接手后执行 `docker compose exec -T webhook-receiver python3 /app/notify.py 事件ID`，填入通知中 `#` 后的 ID。确认只取消升级，不关闭告警。已投递的 critical 事件超过 10 分钟未确认，下一轮检查（约 30 秒）通知 `escalation`；恢复后原团队及已升级渠道收到恢复消息。状态保存在 `notification-state` 卷，勿在生产执行 `down -v`。
- 日报联调：`INSPECTION_WEBHOOK_URL=http://127.0.0.1:5001/report python3 -B inspection/main.py --notify`。先使用测试渠道，再由两名值班人员确认各自收到告警、升级和恢复。
- 5001 仅绑定本机。按 [独立心跳检查](FLEET.md) 配置外部节点时，仅通过受控反向代理开放 `GET /heartbeat`，限制来源，不转发 POST。升级旧环境前同步修改外部检查地址。

## 日志断流

网关每轮输出随机标记并访问示例 Nginx。约 30 秒后分别检索 Loki 中 `job=nginx,logtype=access` 和 `job=docker,compose_service=webhook-receiver`。日报排除测试标记和 Blackbox 请求。通过 `time() - log_canary_last_success_seconds` 查看每路年龄；超过 120 秒再持续 1 分钟触发告警。单路失败先查 Alloy 文件挂载、Docker 服务发现及标签；双路失败检查网关和 Loki 写入、查询、时间同步。远端查看 `log_agent_recent`。心跳不能证明所有文件均已入库。

## 配置备份和恢复

每天运行一次，远程参数由计划任务显式导出，不会自动读取 Compose `.env`。先配置受限的 SSH 账户、主机信任和非交互登录，远端应提供 `sha256sum`：

```bash
BACKUP_REMOTE_HOST=backup@backup.example.invalid BACKUP_REMOTE_DIR=/data/monitor bash deploy/backup.sh
```

本地包和 `.sha256` 默认保留 7 份，异地保留由远端另行管理。远端验证通过才发布正式包。任一阶段失败返回非零；检查 `prometheus/textfile/backup.prom` 的本地、远端状态和最近成功时间。已启用后缺失参数将报错；计划停用需取消两个参数并显式指定 `BACKUP_DISABLE_REMOTE=1`。首次远程配置前，部署脚本不会自动启用异地备份。26 小时无成功备份应排查计划任务和存储空间。

恢复演练：在干净机器准备可信版本的脚本，将目标包和同名 `.sha256` 放到独立目录。核对来源，执行 `BACKUP_DIR=/srv/incoming RESTORE_DIR=/srv/restore bash deploy/backup.sh --restore`。默认取修改时间最新的包；缺少摘要或目标已存在时拒绝恢复。进入恢复目录运行 `docker compose config -q`、`python3 -B deploy/inventory.py --check`。配置包包含 `.env`、配置、看板和运行代码，不包含六类持久卷与报告，须配套[离线快照与恢复](RELIABILITY.md)。
