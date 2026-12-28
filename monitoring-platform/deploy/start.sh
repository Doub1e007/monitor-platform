#!/usr/bin/env bash
# =====================================================================
# 服务启动脚本
#
# 功能：
#   1. 检查 Docker / Compose 可用性
#   2. 启动指定服务（默认核心监控组件；可指定服务名）
#   3. 等待服务就绪（HTTP 探活）
#   4. 输出运行状态
#
# 用法：
#   bash deploy/start.sh                          # 启动核心监控服务
#   bash deploy/start.sh --all                    # 启动全部服务（含 nginx 示例）
#   bash deploy/start.sh grafana prometheus       # 启动指定服务
#   bash deploy/start.sh --services grafana       # 同上（长参数风格）
#
# 退出码：全部就绪 0；存在未就绪 1
# =====================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

init_log
acquire_lock "start"

log_info "============================================================"
log_info " 监控平台服务启动"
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
      echo "用法: bash deploy/start.sh [--all|--services <服务名...>]"
      echo "默认启动核心服务: ${CORE_SERVICES[*]}"
      exit 0
      ;;
    *) SERVICES+=("$1") ;;
  esac
  shift
done

# 未指定服务时，默认启动核心监控组件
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
log_step "[1/4] 前置检查"

require_cmd docker "未安装 Docker"
COMPOSE_CMD="$(detect_compose_cmd)"
[ -n "$COMPOSE_CMD" ] || die "未检测到 Docker Compose"

COMPOSE_FILE="$PROJECT_ROOT/docker-compose.yml"
[ -f "$COMPOSE_FILE" ] || die "未找到编排文件: $COMPOSE_FILE"

if ! docker info >/dev/null 2>&1; then
  die "Docker 守护进程未运行，请先启动: systemctl start docker"
fi
log_info "Docker 运行正常，使用 Compose 命令: $COMPOSE_CMD"
validate_release
if [[ "${DEPLOY_ENV:-}" == production ]]; then
  bash "$SCRIPT_DIR/check_env.sh"
  python3 -B "$SCRIPT_DIR/inventory.py" --check
fi

# ---------------------------------------------------------------------
# 启动服务
# ---------------------------------------------------------------------
log_step "[2/4] 启动服务: ${SERVICES[*]}"

if ! (cd "$PROJECT_ROOT" && $COMPOSE_CMD up -d --no-deps "${SERVICES[@]}" 2>&1 | tee -a "$LOG_FILE"); then
  die "服务启动失败（docker compose up -d 返回非 0）"
fi

# ---------------------------------------------------------------------
# 等待就绪
# ---------------------------------------------------------------------
log_step "[3/4] 等待服务就绪"

ALL_OK=1
for entry in "${HEALTH_URLS[@]}"; do
  svc="${entry%%|*}"
  url="${entry#*|}"
  # 仅检查本次启动的服务
  if printf '%s\n' "${SERVICES[@]}" | grep -qx "$svc"; then
    if wait_http "$svc" "$url" 30 2; then
      :
    else
      ALL_OK=0
    fi
  fi
done

# ---------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------
log_step "[4/4] 启动结果"

# shellcheck disable=SC2086
(cd "$PROJECT_ROOT" && $COMPOSE_CMD ps "${SERVICES[@]}" 2>&1 | tee -a "$LOG_FILE") || true

if [ "$ALL_OK" = "1" ]; then
  if [[ "${DEPLOY_ENV:-}" == production ]]; then
    python3 -B "$SCRIPT_DIR/readiness.py" || die "启动后指标验收未通过"
  fi
  log_info "所有目标服务已就绪 ✔"
  exit 0
else
  log_warn "存在未就绪服务，建议执行 bash deploy/health_check.sh 深入排查"
  exit 1
fi
