#!/usr/bin/env bash
# =====================================================================
# 服务健康检查脚本
#
# 检查项：
#   1. Docker / Compose 可用性
#   2. 目标服务容器状态（running / restarting / exited）
#   3. 容器重启次数（restart 次数异常提示容器反复崩溃）
#   4. HTTP 探活（各服务健康接口）
#   5. 汇总报告（可设置 STRICT_MODE=1 失败即退出非 0）
#
# 用法：
#   bash deploy/health_check.sh                 # 检查核心监控服务
#   bash deploy/health_check.sh --all           # 检查全部服务
#   bash deploy/health_check.sh --services loki alloy
#   STRICT_MODE=1 bash deploy/health_check.sh   # 有失败即退出 1
#
# 退出码：全部健康 0；存在不健康 1
# =====================================================================

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

init_log
acquire_lock "health_check"

log_info "============================================================"
log_info " 监控平台服务健康检查"
log_info " 时间: $(date '+%F %T %Z')"
log_info "============================================================"

# ---------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------
ALL=0
SERVICES=()
while [ $# -gt 0 ]; do
  case "$1" in
    --all) ALL=1 ;;
    --services) ;;              # 由循环末尾统一 shift，避免吞掉首个服务名
    -h|--help)
      echo "用法: bash deploy/health_check.sh [--all|--services <服务名...>]"
      echo "默认检查核心服务: ${CORE_SERVICES[*]}"
      exit 0
      ;;
    *) SERVICES+=("$1") ;;
  esac
  shift
done

if [ "${#SERVICES[@]}" -eq 0 ]; then
  if [ "$ALL" = "1" ]; then
    SERVICES=("${HEALTH_URLS[@]%%|*}")
  else
    SERVICES=("${CORE_SERVICES[@]}")
  fi
fi

# ---------------------------------------------------------------------
# 前置检查
# ---------------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  die "Docker 未安装"
fi
if ! docker info >/dev/null 2>&1; then
  die "Docker 守护进程未运行"
fi
COMPOSE_CMD="$(detect_compose_cmd)"
if [ -z "$COMPOSE_CMD" ]; then
  die "未检测到 Docker Compose"
fi

# ---------------------------------------------------------------------
# 汇总状态
# ---------------------------------------------------------------------
PASS_COUNT=0
FAIL_COUNT=0
WARN_COUNT=0

log_step "[1/3] 容器状态检查（目标: ${SERVICES[*]}）"

# 容器状态总览
(cd "$PROJECT_ROOT" && $COMPOSE_CMD ps -a) | tee -a "$LOG_FILE"
echo ""

for svc in "${SERVICES[@]}"; do
  container="$(cd "$PROJECT_ROOT" && $COMPOSE_CMD ps -a -q "$svc")"
  status="$(docker inspect -f '{{.State.Status}}' "$container" 2>/dev/null || true)"
  if [ -z "$status" ]; then
    FAIL_COUNT=$((FAIL_COUNT + 1))
    log_error "  [FAIL] 服务 $svc 容器不存在（未启动？）"
    continue
  fi

  case "$status" in
    running)
      # 重启次数统计
      restarts="$(docker inspect -f '{{.RestartCount}}' "$container" 2>/dev/null || echo 0)"
      if [ "${restarts:-0}" -gt 0 ] 2>/dev/null; then
        WARN_COUNT=$((WARN_COUNT + 1))
        log_warn "  [WARN] 服务 $svc 运行中，但已重启 $restarts 次（容器可能不稳定）"
      else
        PASS_COUNT=$((PASS_COUNT + 1))
        log_info "  [PASS] 服务 $svc 运行中"
      fi
      ;;
    restarting)
      FAIL_COUNT=$((FAIL_COUNT + 1))
      log_error "  [FAIL] 服务 $svc 处于 restarting（反复重启，请查看日志: docker logs $svc）"
      ;;
    exited|dead)
      FAIL_COUNT=$((FAIL_COUNT + 1))
      log_error "  [FAIL] 服务 $svc 状态为 $status（请查看日志: docker logs $svc）"
      ;;
    *)
      FAIL_COUNT=$((FAIL_COUNT + 1))
      log_error "  [FAIL] 服务 $svc 状态异常: $status"
      ;;
  esac
done

# ---------------------------------------------------------------------
# HTTP 探活
# ---------------------------------------------------------------------
log_step "[2/3] HTTP 健康接口探活"

for entry in "${HEALTH_URLS[@]}"; do
  svc="${entry%%|*}"
  url="${entry#*|}"
  if printf '%s\n' "${SERVICES[@]}" | grep -qx "$svc"; then
    if http_ok "$url" 5; then
      PASS_COUNT=$((PASS_COUNT + 1))
      log_info "  [PASS] HTTP 探活 $svc ($url)"
    else
      FAIL_COUNT=$((FAIL_COUNT + 1))
      log_error "  [FAIL] HTTP 探活失败 $svc ($url)"
    fi
  fi
done

# ---------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------
if [[ "$ALL" == 1 ]]; then
  DEPLOY_ENV=$(cd "$PROJECT_ROOT" && $COMPOSE_CMD config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["webhook-receiver"]["environment"]["DEPLOY_ENV"])')
  export DEPLOY_ENV
fi
if [ "$ALL" = 1 ] && ! STRICT_MODE=1 python3 "$SCRIPT_DIR/readiness.py"; then
  FAIL_COUNT=$((FAIL_COUNT + 1))
  log_error "业务探测、日志链路或采集目标未通过验收"
fi
log_step "[3/3] 检查汇总"

echo ""
log_info "============================================================"
log_info " 健康检查汇总: 通过 $PASS_COUNT 项 / 失败 $FAIL_COUNT 项 / 警告 $WARN_COUNT 项"
log_info " 日志文件: $LOG_FILE"
log_info "============================================================"

if [ "$FAIL_COUNT" -gt 0 ]; then
  if [ "${STRICT_MODE:-0}" = "1" ]; then
    die "健康检查未通过（STRICT_MODE=1 终止）"
  fi
  log_warn "存在不健康项。建议: 1) docker compose logs -f <服务名>  2) docker compose restart <服务名>"
  exit 1
fi

if [ "$WARN_COUNT" -gt 0 ]; then
  log_warn "检查完成，存在 $WARN_COUNT 项警告（容器重启次数异常），请结合 docker logs 排查"
  exit 0
fi

log_info "全部检查通过 ✔"
exit 0
