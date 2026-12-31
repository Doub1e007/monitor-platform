#!/usr/bin/env bash
# =====================================================================
# 配置文件备份脚本
#
# 功能：
#   1. 打包 monitoring-platform 下的全部配置文件（compose / env / 各组件配置 / 看板）
#   2. 保留最近 N 份备份（默认 7 份，可用 BACKUP_KEEP 覆盖）
#   3. 可选：将备份同步到远端（BACKUP_REMOTE_HOST / BACKUP_REMOTE_DIR）
#   4. 输出备份清单与磁盘占用
#
# 用法：
#   bash deploy/backup.sh                      # 执行备份
#   BACKUP_KEEP=14 bash deploy/backup.sh       # 保留 14 份
#   RESTORE_DIR=/tmp/restore bash deploy/backup.sh --restore   # 恢复到指定目录
#   BACKUP_REMOTE_HOST=user@host BACKUP_REMOTE_DIR=/path bash deploy/backup.sh
#
# 退出码：成功 0；失败 1
# =====================================================================

set -euo pipefail
umask 077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

init_log
acquire_lock "backup"

log_info "============================================================"
log_info " 监控平台配置文件备份"
log_info " 时间: $(date '+%F %T %Z')"
log_info "============================================================"

# 保留份数（默认 7）
BACKUP_KEEP="${BACKUP_KEEP:-7}"
# 备份文件名
STAMP="$(date '+%Y%m%d_%H%M%S')_$$"
BACKUP_FILE="$BACKUP_DIR/monitoring-config.$STAMP.tar.gz"

# ---------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------
RESTORE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --restore) RESTORE=1 ;;
    -h|--help)
      echo "用法: bash deploy/backup.sh [--restore]"
      echo "  --restore : 恢复最新备份到显式指定的全新 RESTORE_DIR"
      exit 0
      ;;
    -*) die "未知参数: $1" ;;
    *) RESTORE_DIR="${1:-}" ;;
  esac
  shift
done

# ---------------------------------------------------------------------
# 备份清单（monitoring-platform 下需要纳入备份的配置）
# ---------------------------------------------------------------------
BACKUP_ITEMS=(
  "$PROJECT_ROOT/docker-compose.yml"
  "$PROJECT_ROOT/.env"
  "$PROJECT_ROOT/.env.example"
  "$PROJECT_ROOT/prometheus"
  "$PROJECT_ROOT/alertmanager"
  "$PROJECT_ROOT/grafana/provisioning"
  "$PROJECT_ROOT/grafana/dashboards"
  "$PROJECT_ROOT/loki"
  "$PROJECT_ROOT/promtail"
  "$PROJECT_ROOT/alloy"
  "$PROJECT_ROOT/nginx"
  "$PROJECT_ROOT/blackbox"
  "$PROJECT_ROOT/webhook"
  "$PROJECT_ROOT/deploy"
  "$PROJECT_ROOT/inspection"
  "$PROJECT_ROOT/trading"
  "$PROJECT_ROOT/agent"
  "$PROJECT_ROOT/standby"
)

# 恢复模式
if [ "$RESTORE" = "1" ]; then
  log_step "[1/1] 恢复最新备份"
  [[ -n "${RESTORE_DIR:-}" && ! -e "$RESTORE_DIR" && ! -L "$RESTORE_DIR" ]] || die "请指定不存在的 RESTORE_DIR，禁止覆盖现有目录"
  LATEST="$(ls -1t "$BACKUP_DIR"/monitoring-config.*.tar.gz 2>/dev/null | head -1 || true)"
  if [ -z "$LATEST" ]; then
    die "备份目录中未找到备份文件: $BACKUP_DIR"
  fi
  log_info "恢复备份: $LATEST"
  if [ -f "$LATEST.sha256" ]; then
    (cd "$BACKUP_DIR" && sha256sum -c "$(basename "$LATEST").sha256") || die "备份 SHA-256 不一致"
  else
    die "缺少配套 SHA-256 文件，请先核验备份来源和完整性"
  fi
  tar -tzf "$LATEST" docker-compose.yml prometheus/inventory.json >/dev/null || die "备份损坏或不完整"
  log_info "恢复到目录: $RESTORE_DIR"
  mkdir -p "$(dirname "$RESTORE_DIR")"
  mkdir "$RESTORE_DIR" || die "恢复目标已被使用"
  if tar -xzpf "$LATEST" -C "$RESTORE_DIR" 2>&1 | tee -a "$LOG_FILE"; then
    if [[ -f "$RESTORE_DIR/.env" ]]; then chmod 600 "$RESTORE_DIR/.env"; fi
    log_info "恢复完成 ✔"
    exit 0
  else
    die "恢复失败"
  fi
fi

# ---------------------------------------------------------------------
# 执行备份
# ---------------------------------------------------------------------
STATE="$PROJECT_ROOT/prometheus/textfile/backup.prom"
mkdir -p "$(dirname "$STATE")"
previous_metric() {
  if [ -f "$STATE" ]; then
    awk -v key="$1" '$1 == key && $2 ~ /^[0-9]+$/ {print $2}' "$STATE"
  fi
}
LOCAL_LAST=$(previous_metric monitoring_backup_local_last_success_seconds)
REMOTE_LAST=$(previous_metric monitoring_backup_remote_last_success_seconds)
REMOTE_ENABLED=0
if [ -n "${BACKUP_REMOTE_HOST:-}${BACKUP_REMOTE_DIR:-}" ] || [[ "$(previous_metric monitoring_backup_remote_enabled)" = 1 && "${BACKUP_DISABLE_REMOTE:-0}" != 1 ]]; then
  REMOTE_ENABLED=1
fi
LOCAL_OK=0
REMOTE_OK=0
finish_backup() {
  local result=$?
  trap - EXIT
  trap 'release_lock' EXIT
  rm -f "$BACKUP_FILE.part" "$BACKUP_FILE.sha256.part"
  printf '%s\n' \
    "monitoring_backup_local_success $LOCAL_OK" \
    "monitoring_backup_local_last_success_seconds ${LOCAL_LAST:-0}" \
    "monitoring_backup_remote_enabled $REMOTE_ENABLED" \
    "monitoring_backup_remote_success $REMOTE_OK" \
    "monitoring_backup_remote_last_success_seconds ${REMOTE_LAST:-0}" > "$STATE.tmp"
  chmod 644 "$STATE.tmp"
  mv -f "$STATE.tmp" "$STATE"
  release_lock
  trap - EXIT
  exit "$result"
}
trap finish_backup EXIT
[[ "$BACKUP_KEEP" =~ ^[1-9][0-9]*$ ]] || die "BACKUP_KEEP 必须为正整数"
log_step "[1/4] 收集配置文件清单"

# 备份目录可能尚未创建（首次单独执行本脚本时），这里兜底创建，
# 否则 tar 会因目标目录不存在直接失败。
mkdir -p "$BACKUP_DIR"

# 过滤不存在/无内容的项
EXIST_ITEMS=()
for item in "${BACKUP_ITEMS[@]}"; do
  if [ -e "$item" ]; then
    EXIST_ITEMS+=("$item")
    log_info "  纳入备份: ${item#"$PROJECT_ROOT"/}"
  else
    log_warn "  跳过（不存在）: ${item#"$PROJECT_ROOT"/}"
  fi
done

if [ "${#EXIST_ITEMS[@]}" -eq 0 ]; then
  die "没有可备份的配置文件"
fi

log_step "[2/4] 打包配置"

# 以相对路径打包，便于恢复时目录清晰
if ! (cd "$PROJECT_ROOT" && tar --exclude='prometheus/textfile/backup.prom*' --exclude='prometheus/textfile/inspection.prom*' --exclude='__pycache__' -czf "$BACKUP_FILE.part" "${EXIST_ITEMS[@]#"$PROJECT_ROOT"/}" 2>&1 | tee -a "$LOG_FILE"); then
  die "打包失败"
fi

SIZE="$(du -h "$BACKUP_FILE.part" | awk '{print $1}')"

# 校验包完整性
log_step "[3/4] 校验备份完整性"
if tar -tzf "$BACKUP_FILE.part" docker-compose.yml prometheus/inventory.json webhook/server.py webhook/notify.py webhook/canary.py webhook/duty.py webhook/ops.py webhook/ui/index.html deploy/deploy.sh deploy/preflight.py inspection/main.py inspection/period.py \
    trading/__init__.py trading/__main__.py trading/daily.py trading/engine.py trading/exporter.py trading/schedule.py trading/orders.py trading/simulator.py trading/calendar.json trading/profile.json \
    alloy/config.alloy alloy/docker.alloy blackbox/config.yml >/dev/null 2>&1; then
  DIGEST=$(sha256sum "$BACKUP_FILE.part" | awk '{print $1}')
  printf '%s  %s\n' "$DIGEST" "$(basename "$BACKUP_FILE")" > "$BACKUP_FILE.sha256.part"
  mv -f "$BACKUP_FILE.sha256.part" "$BACKUP_FILE.sha256"
  mv -f "$BACKUP_FILE.part" "$BACKUP_FILE"
  LOCAL_LAST=$(date +%s)
  LOCAL_OK=1
  log_info "备份校验通过（可正常解包）✔"
else
  die "备份文件校验失败"
fi

# ---------------------------------------------------------------------
# 清理旧备份
# ---------------------------------------------------------------------
log_step "[4/4] 清理旧备份（保留最近 $BACKUP_KEEP 份）"

COUNT_ALL=0
COUNT_REMOVED=0
while IFS= read -r f; do
  COUNT_ALL=$((COUNT_ALL + 1))
  if [ "$COUNT_ALL" -gt "$BACKUP_KEEP" ]; then
    rm -f "$f" "$f.sha256"
    COUNT_REMOVED=$((COUNT_REMOVED + 1))
    log_info "  已清理旧备份: $(basename "$f")"
  fi
done < <(ls -1t "$BACKUP_DIR"/monitoring-config.*.tar.gz 2>/dev/null || true)

# ---------------------------------------------------------------------
# 可选：远端同步
# ---------------------------------------------------------------------
if [ "$REMOTE_ENABLED" = 1 ]; then
  [[ "${BACKUP_REMOTE_HOST:-}" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ && "${BACKUP_REMOTE_DIR:-}" =~ ^/[a-zA-Z0-9_./-]+$ ]] || die "异地备份需要同时提供有效的 SSH 主机和绝对目录"
  log_step "[5/5] 同步备份到远端: ${BACKUP_REMOTE_HOST}:${BACKUP_REMOTE_DIR}"
  require_cmd scp "需要安装 openssh-client"
  require_cmd ssh
  require_cmd sha256sum
  SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=3)
  REMOTE_FILE="${BACKUP_REMOTE_DIR}/$(basename "$BACKUP_FILE")"
  ssh "${SSH_OPTS[@]}" "$BACKUP_REMOTE_HOST" "umask 077 && mkdir -p '$BACKUP_REMOTE_DIR'" \
    && scp -q "${SSH_OPTS[@]}" "$BACKUP_FILE" "$BACKUP_REMOTE_HOST:$REMOTE_FILE.part" \
    && ssh "${SSH_OPTS[@]}" "$BACKUP_REMOTE_HOST" "umask 077 && echo '$DIGEST  $REMOTE_FILE.part' | sha256sum -c - && echo '$DIGEST  $(basename "$REMOTE_FILE")' > '$REMOTE_FILE.sha256' && mv -f '$REMOTE_FILE.part' '$REMOTE_FILE'" \
    || die "本地备份成功，但异地同步或 SHA-256 校验失败"
  REMOTE_OK=1
  REMOTE_LAST=$(date +%s)
  log_info "异地备份校验通过 ✔"
fi

# ---------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------
echo ""
log_info "============================================================"
log_info " 备份汇总"
log_info "  备份文件 : $BACKUP_FILE （${SIZE}）"
log_info "  备份目录 : $BACKUP_DIR"
log_info "  当前份数 : $COUNT_ALL  清理 : $COUNT_REMOVED  保留 : $BACKUP_KEEP"
log_info "  日志文件 : $LOG_FILE"
log_info "============================================================"
log_info "恢复方式: RESTORE_DIR=/path bash deploy/backup.sh --restore"

exit 0
