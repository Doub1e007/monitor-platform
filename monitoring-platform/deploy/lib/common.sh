#!/usr/bin/env bash
# =====================================================================
# 公共函数库：日志输出 / 错误处理 / 锁 / 基础校验工具
#
# 《基于 Docker 容器化的服务器监控与日志分析平台》
# 运维自动化脚本 公共模块
#
# 使用方式：在脚本头部 source 本文件
#   source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/common.sh"
# =====================================================================

# ---------------------------------------------------------------------
# 0. 基础环境配置（可被外部环境变量覆盖）
# ---------------------------------------------------------------------
# 路径约定：lib/common.sh → deploy/ → monitoring-platform/
# 注意：本文件可能被 source，BASH_SOURCE[0] 指向 common.sh 自身，
#       因此基于本文件所在目录（lib/）向上推导，保证路径与调用者无关。
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export SCRIPT_DIR="${SCRIPT_DIR:-$(cd "$LIB_DIR/.." && pwd)}"   # deploy 目录
export PROJECT_ROOT="${PROJECT_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"   # monitoring-platform 目录

# 日志目录（默认 $PROJECT_ROOT/logs，可用 LOG_DIR 覆盖）
export LOG_DIR="${LOG_DIR:-$PROJECT_ROOT/logs}"

# 备份目录（默认 $PROJECT_ROOT/backups，可用 BACKUP_DIR 覆盖）
export BACKUP_DIR="${BACKUP_DIR:-$PROJECT_ROOT/backups}"

# 数据卷前缀（docker-compose name 字段，用于 docker volume ls 过滤）
export COMPOSE_PROJECT="${COMPOSE_PROJECT:-monitoring}"

# 各服务探活地址（容器内网端口；宿主机端口不同时以 docker compose ps 为准）
export HEALTH_URLS=(
  "prometheus|http://127.0.0.1:9090/-/ready"
  "alertmanager|http://127.0.0.1:9093/-/ready"
  "blackbox|http://127.0.0.1:9115/metrics"
  "grafana|http://127.0.0.1:3000/api/health"
  "node-exporter|http://127.0.0.1:9100/metrics"
  "cadvisor|http://127.0.0.1:8080/metrics"
  "loki|http://127.0.0.1:3100/ready"
  "alloy|http://127.0.0.1:9080/-/ready"
  "nginx|http://127.0.0.1:8081/"
  "webhook-receiver|http://127.0.0.1:5001/"
  "ops-console|http://127.0.0.1:8090/health"
)

# 关键服务清单（start/stop/health 默认只针对核心监控组件）
export CORE_SERVICES=(prometheus alertmanager grafana node-exporter cadvisor loki alloy nginx webhook-receiver blackbox ops-console)

# 容错开关：非零则检查不通过即终止，默认关（继续执行并汇总报告）
export STRICT_MODE="${STRICT_MODE:-0}"

# ---------------------------------------------------------------------
# 1. 颜色定义（输出到非终端时自动禁用）
# ---------------------------------------------------------------------
if [ -t 1 ]; then
  C_RED=$'\033[31m';   C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'
  C_BLUE=$'\033[34m';  C_CYAN=$'\033[36m';  C_BOLD=$'\033[1m'
  C_RESET=$'\033[0m'
else
  C_RED=""; C_GREEN=""; C_YELLOW=""; C_BLUE=""; C_CYAN=""; C_BOLD=""; C_RESET=""
fi

# ---------------------------------------------------------------------
# 2. 日志工具（时间戳 + 级别 + 输出到终端与日志文件）
# ---------------------------------------------------------------------
# 日志级别
LOG_LEVEL_INFO=0
LOG_LEVEL_WARN=1
LOG_LEVEL_ERROR=2

init_log() {
  # 初始化日志目录与当前日志文件
  mkdir -p "$LOG_DIR" || { echo "[FATAL] 无法创建日志目录: $LOG_DIR" >&2; exit 1; }
  LOG_FILE="$LOG_DIR/$(basename "${BASH_SOURCE[1]:-$0}" .sh).$(date +%Y%m%d).log"
  : >> "$LOG_FILE"
}

log() {
  # 用法: log <级别:INFO|WARN|ERROR> <消息...>
  local level="$1"; shift
  local ts
  ts="$(date '+%Y-%m-%d %H:%M:%S')"
  local color="$C_RESET" lv="INFO"
  case "$level" in
    INFO)  color="$C_GREEN"; lv="INFO" ;;
    WARN)  color="$C_YELLOW"; lv="WARN" ;;
    ERROR) color="$C_RED";   lv="ERROR" ;;
    STEP)  color="$C_CYAN";  lv="STEP" ;;
    *)     color="$C_RESET"; lv="INFO" ;;
  esac
  local line="[$ts] [$lv] $*"
  echo -e "${color}${line}${C_RESET}"
  if [ -n "${LOG_FILE:-}" ]; then
    echo "$line" >> "$LOG_FILE"
  fi
}

log_info()  { log INFO  "$*"; }
log_warn()  { log WARN  "$*"; }
log_error() { log ERROR "$*"; }
log_step()  { log STEP  "==> $*"; }

# ---------------------------------------------------------------------
# 3. 错误处理辅助
# ---------------------------------------------------------------------
# 失败退出；STRICT_MODE=1 时检查类失败也会直接退出
die() {
  log_error "$*"
  exit 1
}

# 断言命令存在，缺失则报错退出
require_cmd() {
  local cmd="$1" desc="${2:-}"
  if ! command -v "$cmd" >/dev/null 2>&1; then
    die "缺少必要命令: $cmd${desc:+（$desc）}"
  fi
}

# ---------------------------------------------------------------------
# 4. 互斥锁（防止脚本并发执行导致状态错乱）
# ---------------------------------------------------------------------
LOCK_DIR="${LOCK_DIR:-$PROJECT_ROOT/logs/.locks}"
acquire_lock() {
  # 用法: acquire_lock <锁名>
  local name="$1"
  mkdir -p "$LOCK_DIR"
  LOCK_FILE="$LOCK_DIR/$name.lock"
  if ! mkdir "$LOCK_FILE" 2>/dev/null; then
    local pid
    pid="$(cat "$LOCK_FILE/pid" 2>/dev/null || echo 未知)"
    log_error "已有同名任务在执行（PID: $pid）。如确认无残留，请删除 $LOCK_FILE 后重试。"
    exit 1
  fi
  echo "$$" > "$LOCK_FILE/pid"
  trap 'release_lock' EXIT
}

release_lock() {
  [ -n "${LOCK_FILE:-}" ] && rm -rf "$LOCK_FILE"
}

# ---------------------------------------------------------------------
# 5. 通用工具函数
# ---------------------------------------------------------------------
# 是否为 root
is_root() { [ "$(id -u)" -eq 0 ]; }

# 校验端口占用：占返回 0，空闲返回 1（找不到 ss/netstat 时降级返回 1 并告警）
port_in_use() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}$"
  elif command -v netstat >/dev/null 2>&1; then
    netstat -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}$"
  else
    log_warn "未找到 ss/netstat，端口检查降级跳过（端口 $port）"
    return 1
  fi
}

# 带超时的 HTTP 探活
http_ok() {
  # 用法: http_ok <url> [超时秒数]
  local url="$1" timeout="${2:-3}"
  curl -sf -m "$timeout" -o /dev/null "$url" >/dev/null 2>&1
}

# 等待某服务 HTTP 就绪
wait_http() {
  # 用法: wait_http <服务名> <url> <重试次数> <间隔秒>
  local name="$1" url="$2" retries="${3:-30}" interval="${4:-2}" i
  for ((i = 1; i <= retries; i++)); do
    if http_ok "$url"; then
      log_info "服务 $name 就绪（第 ${i} 次探测成功）"
      return 0
    fi
    sleep "$interval"
  done
  log_error "服务 $name 在 ${retries} 次探测（间隔 ${interval}s）后仍未就绪: $url"
  return 1
}

# docker compose 命令探测（兼容 docker compose / docker-compose）
detect_compose_cmd() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "docker compose"
  elif command -v docker-compose >/dev/null 2>&1; then
    echo "docker-compose"
  else
    echo ""
  fi
}

validate_release() {
  local mode
  mode=$(cd "$PROJECT_ROOT" && $COMPOSE_CMD config --format json | python3 -B deploy/preflight.py) || die "上线检查失败，请先修正配置"
  if [[ "$mode" == production ]]; then
    export STRICT_MODE=1 DEPLOY_ENV=production
    log_info "生产配置检查通过，强制严格验收"
  fi
}
