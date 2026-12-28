# 第十阶段：可靠发布与灾备

[全部文档](../../README.md#文档导航) · [值班台](DESK.md) · [测试记录](VALIDATION.md)

以下命令在对应主机的 `monitoring-platform/` 执行。先确定可接受的数据损失（RPO）和恢复时间（RTO），记录实际演练耗时。独立观测负责在中心中断期间发现问题，离线快照负责恢复数据，两者都不是在线主备切换。

## 1. 生产门禁

使用 `bash deploy/monitor.sh deploy` 或 `start`，不要用裸 `docker compose up` 代替。裸 Compose 不执行主机端的完整预检。`.env` 默认仍是演示环境，`NOTIFY_MODE` 与 `DEPLOY_ENV` 是两个不同的开关。

1. 在受限 `.env` 设置 `DEPLOY_ENV=production`、`NOTIFY_MODE=production`、独立的 Grafana 密码（至少 12 位）、真实 HTTPS 看板和手册地址、主备渠道。参考[通知参数](OPERATIONS.md)。旧 Grafana 数据卷更改 `.env` 不会自动重置已有账号，请用管理员流程核对真实密码。
2. 至少接入一个真实业务入口，配置中心清单与可选中间件，执行 `bash deploy/monitor.sh inventory` 并人工审核变化。生产发布只检查同步结果，不静默重写预期基线。所有中心机端口必须只绑定回环；项目磁盘可用空间至少 20 GiB，另行核对 Docker 数据盘。
3. 默认 `REMOTE_BACKUP_POLICY=required`，先通过 `BACKUP_REMOTE_HOST` 和 `BACKUP_REMOTE_DIR` 执行[异地配置备份](OPERATIONS.md)，需要最近一次成功且不超过 26 小时。首次恢复时也须重新备份；原备份状态不会随配置包恢复。仅经明确风险评估才可临时设置 `warn`，并在恢复后改回。该凭据只证明配置包已上传并校验，不证明数据卷已有副本。
4. 部署时生产模式禁止跳过环境检查，强制核对业务探测、主机采集、日志心跳、网关生产模式、Watchdog、调度器与待投递队列。发布后运行 `bash deploy/monitor.sh health --all`，再验证一次实际值班渠道签收与恢复。预检不主动向企业账号发消息。

## 2. 独立观测节点

在不同电源、网络及存储故障域的 Linux 主机准备 `standby/`、`blackbox/`、`alertmanager/`、`webhook/`。中心机只向该机代理 `GET /heartbeat`；业务入口应按真实访问路径探测，不依赖中心机代理。使用独立的通知账号和网络出口。

```bash
install -d -m 700 /srv/observer-targets
cp -n standby/example/*.json /srv/observer-targets/
export OBSERVER_TARGETS=/srv/observer-targets
```

编辑 `web.json`，保留一组 `service=central-heartbeat,module=heartbeat`，另设至少一个真实业务目标。可在 `nodes.json` 配置允许该节点访问的 Node Exporter，否则保留 `[]`。在受限环境文件中导出 `OBSERVER_ROUTES`（与中心 `NOTIFY_ROUTES` 同结构，至少包含独立 `default` 和 `escalation`）、`OBSERVER_URL`、`RUNBOOK_URL`，不要使用示例地址或共享中心凭据。

```bash
docker compose -f standby/compose.yml config -q
docker compose -f standby/compose.yml up -d
curl -fsSG http://127.0.0.1:19090/api/v1/query --data-urlencode 'query=probe_success{job="observer-http"}'
```

在隔离演练中切断测试心跳地址，确认中心探测失败、业务探测仍正常、独立通知有故障及恢复两条记录。另有旧式[单脚本外部检查](FLEET.md)，两种方式同时启用时注意接收端去重。独立观测不复制主站 Grafana、Loki 及历史指标。

## 3. 离线数据快照

`deploy/backup.sh` 保存配置与代码，`deploy/recovery.py` 另存 Prometheus、Grafana、Loki、Alertmanager、通知事件、日志位置六个卷及规范命名的日/周/月报告。默认 Compose 项目名 `monitoring`，项目名不同需显式传 `--project`。快照必须在批准备份窗口停写；不要在生产直接照抄停服指令。

1. 确认独立观测和通知工作正常。预拉 `python:3.12-alpine`，核对目录容量、备份目标和权限，先完成配置备份。暂停巡检、定时备份与发布任务。经批准后执行 `docker compose stop`，确认所有写入者已停。不要执行 `down -v`。
2. 在受限的独立目录中创建一个不存在的快照路径：

```bash
python3 -B deploy/recovery.py snapshot /srv/snapshots/run-001 --project monitoring
python3 -B deploy/recovery.py verify /srv/snapshots/run-001
```

3. 无论快照是否成功，都要及时核对并恢复原服务：原容器未删除时用 `docker compose start`，再运行 `bash deploy/monitor.sh health --all`，恢复计划任务并核对独立节点。失败的快照不能算备份成功。
4. 工具核对卷归属与占用，临时容器无网络，只读导出，完成后校验再发布。清单记录 SHA-256，拒绝符号链接和特殊文件；含特殊文件的卷请改用经过验证的存储快照。摘要校验不提供加密或可信来源保证。由运维人员使用已有的加密备份系统异地复制完整目录、配置包和摘要，定期核对远端副本和保留期。脚本不自动上传数据卷。

## 4. 在干净主机恢复

从可信源取回相同版本的配置包、配套摘要和快照。还原前确认项目、目标目录、所有卷名、容器名与端口均未被占用。不要在运行中的中心机并行拉起第二份固定端口和容器名相同的栈。

```bash
BACKUP_DIR=/srv/incoming/config RESTORE_DIR=/srv/recovered bash deploy/backup.sh --restore
cd /srv/recovered
python3 -B deploy/recovery.py verify /srv/incoming/run-001
python3 -B deploy/recovery.py restore /srv/incoming/run-001 --project restored --reports /srv/recovered/reports
export COMPOSE_PROJECT_NAME=restored
docker compose config -q
python3 -B deploy/inventory.py --check
```

目标卷或报告目录已存在时拒绝覆盖。中途失败保留已恢复的卷供核查，使用新的项目名和目录重试。后续命令必须保持恢复项目名，避免误启空卷。**恢复的事件库可能有待投递任务**，演练须先隔离生产出口并改用测试渠道。核对原有 Grafana 账号、时间范围内的历史指标与日志、静默、事件、断点和报告，再检查真实告警、确认和恢复。确认恢复耗时与数据时间点满足目标后才切流。

## 5. 兼容版本发布与自动回滚

适用于同项目、服务集合与卷挂载不变、存储格式兼容的版本。首次从 Promtail 升级、新增服务、变更持久化组件镜像或数据库格式时必须走人工迁移和恢复演练。**本轮从旧版本升级属于人工迁移**，见[采集器迁移](LOGGING.md)。

```bash
bash deploy/monitor.sh rollout /srv/releases/candidate
bash deploy/monitor.sh rollout /srv/releases/candidate --apply
```

原目录必须与当前容器的 Compose 工作目录一致，候选版本是审核过的独立目录，须准备 `.env`、同步后的清单及部署脚本。两边都不应在发布期间被修改。预览检查配置、当前健康及镜像；`--apply` 才开始实际操作。暂停定时写入，准备足够空间复制现有报告与默认备份目录，或让两版指向同一持久目录。旧目录保留 `.releases/<编号>/events.jsonl` 和镜像锁定文件。发布成功后把定时任务切到新目录。

状态服务使用原容器实际镜像 ID；候选验收失败则用原目录、固定镜像重新创建并验收。返回 `0` 表示新版本通过；`1` 可能是预检中止或已回滚，应检查最后的 `rolled_back` 记录；`2` 且日志为 `rollback_failed` 时立即人工接管。不会回滚业务数据、执行数据库降级、覆盖运行配置或保证零停机。不要在切换期间清理镜像。
