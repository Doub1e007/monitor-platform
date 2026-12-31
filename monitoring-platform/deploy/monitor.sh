#!/usr/bin/env bash
# =====================================================================
# 运维自动化 一键入口
#
# 子命令：
#   check    环境检查            bash deploy/monitor.sh check
#   deploy   自动部署            bash deploy/monitor.sh deploy
#   start    启动服务            bash deploy/monitor.sh start [--all|服务名...]
#   stop     停止服务            bash deploy/monitor.sh stop [--all|服务名...]
#   restart  重启服务            bash deploy/monitor.sh restart [服务名...]
#   status   服务状态            bash deploy/monitor.sh status
#   health   健康检查            bash deploy/monitor.sh health [--all|--services 服务名...]
#   backup   配置备份            bash deploy/monitor.sh backup
#   logs     查看服务日志        bash deploy/monitor.sh logs <服务名>
#   all      一键：检查→备份→部署→健康检查
#
# 用法示例：
#   bash deploy/monitor.sh all                 # 完整运维流程
#   bash deploy/monitor.sh health --all
#   bash deploy/monitor.sh logs grafana
# =====================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

init_log

usage() {
  cat <<'EOF'
监控平台运维自动化脚本 - 使用说明
============================================================
用法: bash deploy/monitor.sh <子命令> [参数...]

子命令:
  check                环境检查
  inventory [--check | --change FILE [--apply]]  同步、检查或审核资产变更
  inspect [--notify] [--strict]  生成每日运维报告，可选推送摘要
  trading [--list | --scenario NAME | --input FILE]  只读交易模拟巡检
  report weekly|monthly [--as-of DATE] [--notify]  汇总前一完整周或月
  deploy               自动部署（检查→拉镜像→启动→健康检查）
  rollout DIR [--apply]  兼容版本发布，默认仅预检
  remediate inspection|backup [--apply --reason 原因]  仅处理正在触发的任务告警
  start [服务名...]    启动服务（默认核心服务；--all 全部）
  stop [服务名...]     停止服务（默认核心服务；--all 全部）
  restart [服务名...]  重启服务（默认核心服务）
  status               查看容器状态
  health [--all]       健康检查（默认核心服务）
  backup               配置文件备份（保留最近 7 份）
  logs <服务名>        查看指定服务日志
  all                  一键运维：环境检查→备份→部署→健康检查

常用示例:
  bash deploy/monitor.sh all
  bash deploy/monitor.sh health --all
  bash deploy/monitor.sh logs loki
  STRICT_MODE=1 bash deploy/monitor.sh deploy   # 检查失败即终止
============================================================
EOF
}

# 校验 docker compose 可用性（stop/status/logs 需要）
require_compose() {
  require_cmd docker "未安装 Docker"
  if [ -z "$(detect_compose_cmd)" ]; then
    die "未检测到 Docker Compose"
  fi
}

CMD="${1:-}"
shift || true

case "$CMD" in
  trading)
    cd "$PROJECT_ROOT"
    python3 -B -m trading "$@"
    ;;
  report)
    acquire_lock report
    python3 -B "$PROJECT_ROOT/inspection/period.py" "$@"
    ;;
  inspect)
    acquire_lock "inspection"
    python3 -B "$PROJECT_ROOT/inspection/main.py" "$@"
    ;;
  inventory)
    acquire_lock inventory
    python3 "$SCRIPT_DIR/inventory.py" "$@"
    ;;
  check)
    bash "$SCRIPT_DIR/check_env.sh" "$@"
    ;;
  deploy)
    bash "$SCRIPT_DIR/deploy.sh" "$@"
    ;;
  rollout)
    acquire_lock rollout
    python3 -B "$SCRIPT_DIR/rollout.py" "$@"
    ;;
  remediate)
    acquire_lock remediation
    python3 -B "$SCRIPT_DIR/remediate.py" "$@"
    ;;
  start)
    bash "$SCRIPT_DIR/start.sh" "$@"
    ;;
  stop)
    require_compose
    COMPOSE_CMD="$(detect_compose_cmd)"
    SERVICES=("${CORE_SERVICES[@]}")
    if [ "${1:-}" = "--all" ]; then
      shift
      SERVICES=("${HEALTH_URLS[@]%%|*}")
    elif [ $# -gt 0 ]; then
      SERVICES=("$@")
    fi
    log_step "停止服务: ${SERVICES[*]}"
    # shellcheck disable=SC2086
    (cd "$PROJECT_ROOT" && $COMPOSE_CMD stop "${SERVICES[@]}" 2>&1 | tee -a "$LOG_FILE")
    log_info "服务已停止 ✔"
    ;;
  restart)
    require_compose
    COMPOSE_CMD="$(detect_compose_cmd)"
    SERVICES=("${CORE_SERVICES[@]}")
    if [ "${1:-}" = "--all" ]; then
      shift
      SERVICES=("${HEALTH_URLS[@]%%|*}")
    elif [ $# -gt 0 ]; then
      SERVICES=("$@")
    fi
    log_step "重启服务: ${SERVICES[*]}"
    # shellcheck disable=SC2086
    (cd "$PROJECT_ROOT" && $COMPOSE_CMD restart "${SERVICES[@]}" 2>&1 | tee -a "$LOG_FILE")
    log_info "服务已重启 ✔"
    ;;
  status)
    require_compose
    COMPOSE_CMD="$(detect_compose_cmd)"
    # shellcheck disable=SC2086
    (cd "$PROJECT_ROOT" && $COMPOSE_CMD ps 2>&1 | tee -a "$LOG_FILE")
    ;;
  health)
    bash "$SCRIPT_DIR/health_check.sh" "$@"
    ;;
  backup)
    bash "$SCRIPT_DIR/backup.sh" "$@"
    ;;
  logs)
    require_compose
    COMPOSE_CMD="$(detect_compose_cmd)"
    SVC="${1:-}"
    [ -n "$SVC" ] || die "用法: bash deploy/monitor.sh logs <服务名>（如 loki alloy grafana）"
    # shellcheck disable=SC2086
    (cd "$PROJECT_ROOT" && $COMPOSE_CMD logs --tail=100 -f "$SVC" 2>&1 | tee -a "$LOG_FILE")
    ;;
  all)
    log_info "==================== 一键运维流程开始 ===================="
    # check_env.sh 有失败项即返回 1；非严格模式下应继续后续流程，
    # 用 || 兜底避免 set -e 让一键流程在第一步中断。
    bash "$SCRIPT_DIR/check_env.sh" || {
      if [ "${STRICT_MODE:-0}" = 1 ]; then die "环境检查未通过"; fi
      log_warn "环境检查存在失败项，继续后续流程"
    }
    bash "$SCRIPT_DIR/backup.sh"
    bash "$SCRIPT_DIR/deploy.sh"
    bash "$SCRIPT_DIR/health_check.sh"
    log_info "==================== 一键运维流程完成 ✔ ===================="
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    usage
    die "未知子命令: $CMD"
    ;;
esac

exit 0
