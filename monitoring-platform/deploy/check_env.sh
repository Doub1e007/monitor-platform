#!/usr/bin/env bash
# =====================================================================
# 环境检查脚本
#
# 检查项：
#   1. Linux 发行版 / 内核 / 架构
#   2. Docker 是否安装 / 守护进程是否运行 / 版本
#   3. Docker Compose 是否可用 / 版本
#   4. 监控平台端口占用情况
#   5. 磁盘空间（容器镜像与数据卷所需）
#
# 用法：
#   bash deploy/check_env.sh            # 输出检查报告，不终止（推荐）
#   STRICT_MODE=1 bash deploy/check_env.sh   # 检查失败即退出非 0
#
# 退出码：全部通过 0；存在失败项 1（STRICT_MODE 下）
# =====================================================================

set -u   # 未定义变量报错（不用 -e，允许检查继续并汇总）

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

# 汇总状态
PASS_COUNT=0
FAIL_COUNT=0
WARN_COUNT=0

# 检查项记录：通过 / 失败 / 警告
pass() { PASS_COUNT=$((PASS_COUNT + 1)); log_info  "  [PASS] $*"; }
fail() { FAIL_COUNT=$((FAIL_COUNT + 1)); log_error "  [FAIL] $*"; }
warn() { WARN_COUNT=$((WARN_COUNT + 1)); log_warn  "  [WARN] $*"; }

# 需要检查占用的端口（与 docker-compose.yml 暴露端口一致）
CHECK_PORTS=(3000 5001 8080 8081 8090 9090 9093 9100 9080 3100 9115)

init_log
acquire_lock "check_env"

log_step "开始环境检查"
log_info "检查时间: $(date '+%F %T %Z')"
log_info "检查主机: $(hostname 2>/dev/null || echo unknown)"
log_info "项目根目录: $PROJECT_ROOT"

# ---------------------------------------------------------------------
# 1. Linux 版本检查
# ---------------------------------------------------------------------
log_step "[1/5] Linux 系统信息"

if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  log_info "  发行版    : $PRETTY_NAME"
  log_info "  版本号    : ${VERSION_ID:-未知}"
  pass "Linux 发行版识别: ${PRETTY_NAME:-$NAME}"
else
  fail "无法识别 Linux 发行版（/etc/os-release 不存在）"
fi

log_info "  内核版本  : $(uname -r)"
log_info "  系统架构  : $(uname -m)"
log_info "  CPU 核数  : $(nproc 2>/dev/null || echo 未知)"
log_info "  内存总量  : $(free -h 2>/dev/null | awk '/^Mem:/{print $2}' || echo 未知)"

# 兼容性提示（非阻断）
case "${ID:-}" in
  centos|rhel|rocky|almalinux|ubuntu|debian|kylin|openEuler)
    pass "系统受支持: $PRETTY_NAME" ;;
  *)
    warn "非主流发行版，脚本基于 systemd + Docker 设计，请确认兼容性" ;;
esac

# 架构检查（镜像为 amd64/arm64 通用）
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|aarch64|arm64) pass "架构受支持: $ARCH" ;;
  *) warn "非常见架构: $ARCH，镜像拉取可能需要指定平台" ;;
esac

# ---------------------------------------------------------------------
# 2. Docker 状态检查
# ---------------------------------------------------------------------
log_step "[2/5] Docker 状态"

if ! command -v docker >/dev/null 2>&1; then
  fail "Docker 未安装（参考: https://docs.docker.com/engine/install/）"
else
  log_info "  Docker 客户端版本: $(docker version --format '{{.Client.Version}}' 2>/dev/null || echo 获取失败)"

  if docker info >/dev/null 2>&1; then
    pass "Docker 守护进程运行中"
    DOCKER_INFO="$(docker info 2>/dev/null)"
    log_info "  服务端版本  : $(echo "$DOCKER_INFO" | awk -F': ' '/Server Version/{print $2}')"
    log_info "  容器数量    : $(echo "$DOCKER_INFO" | awk -F': ' '/Containers:/{print $2}')"
    log_info "  镜像数量    : $(echo "$DOCKER_INFO" | awk -F': ' '/Images:/{print $2}')"
    log_info "  存储驱动    : $(echo "$DOCKER_INFO" | awk -F': ' '/Storage Driver/{print $2}')"
    log_info "  Docker Root : $(echo "$DOCKER_INFO" | awk -F': ' '/Docker Root Dir/{print $2}')"

    # 守护进程根目录磁盘空间
    DOCKER_ROOT="$(echo "$DOCKER_INFO" | awk -F': ' '/Docker Root Dir/{print $2}')"
    if [ -n "$DOCKER_ROOT" ] && [ -d "$DOCKER_ROOT" ]; then
      FREE_GB="$(df -BG "$DOCKER_ROOT" 2>/dev/null | awk 'NR==2{print $4}' | tr -d 'G')"
      if [ -n "$FREE_GB" ] && [ "$FREE_GB" -lt 10 ] 2>/dev/null; then
        warn "Docker 数据目录剩余空间不足 10G（当前 ${FREE_GB}G），请关注磁盘"
      else
        pass "Docker 数据目录磁盘空间充足（剩余 ${FREE_GB:-?}G）"
      fi
    fi

    # systemd 托管判断
    if command -v systemctl >/dev/null 2>&1 && systemctl is-active docker >/dev/null 2>&1; then
      log_info "  Docker 由 systemd 托管（docker.service 运行中）"
    fi
  else
    fail "Docker 守护进程未运行（docker info 失败）。尝试: systemctl start docker"
  fi
fi

# ---------------------------------------------------------------------
# 3. Docker Compose 状态检查
# ---------------------------------------------------------------------
log_step "[3/5] Docker Compose 状态"

COMPOSE_CMD="$(detect_compose_cmd)"
if [ -n "$COMPOSE_CMD" ]; then
  pass "Docker Compose 可用: $COMPOSE_CMD"
  # shellcheck disable=SC2086
  log_info "  Compose 版本: $($COMPOSE_CMD version 2>&1 | head -1)"
else
  fail "Docker Compose 不可用（需 docker compose 插件或 docker-compose）"
fi

# 校验编排文件语法
if [ -f "$PROJECT_ROOT/docker-compose.yml" ]; then
  if [ -n "$COMPOSE_CMD" ] && (cd "$PROJECT_ROOT" && $COMPOSE_CMD config -q >/dev/null 2>&1); then
    pass "docker-compose.yml 配置校验通过"
  else
    fail "docker-compose.yml 配置校验失败（请检查 YAML 语法 / 环境变量）"
  fi
else
  fail "未找到编排文件: $PROJECT_ROOT/docker-compose.yml"
fi

# ---------------------------------------------------------------------
# 4. 端口占用检查
# ---------------------------------------------------------------------
log_step "[4/5] 端口占用检查（监控平台所需端口）"

for port in "${CHECK_PORTS[@]}"; do
  if port_in_use "$port"; then
    # 排除“已被本平台自身容器占用”的情况（服务已运行属正常）
    if [ -n "$COMPOSE_CMD" ] && (cd "$PROJECT_ROOT" && $COMPOSE_CMD ps --format '{{.Ports}}' 2>/dev/null) | grep -qE ":${port}->"; then
      pass "端口 $port 已被本平台容器占用（正常，服务已在运行）"
    else
      fail "端口 $port 已被其他进程占用"
    fi
  else
    pass "端口 $port 空闲"
  fi
done

# ---------------------------------------------------------------------
# 5. 磁盘空间 / 日志目录预检
# ---------------------------------------------------------------------
log_step "[5/5] 磁盘空间与目录准备"

# 项目所在磁盘空间（镜像 + 数据卷）
FREE_GB="$(df -BG "$PROJECT_ROOT" 2>/dev/null | awk 'NR==2{print $4}' | tr -d 'G')"
if [ -n "$FREE_GB" ]; then
  if [ "$FREE_GB" -lt 20 ] 2>/dev/null; then
    warn "项目磁盘剩余空间不足 20G（当前 ${FREE_GB}G），监控数据（Loki/TSDB）增长可能较快"
  else
    pass "项目磁盘空间充足（剩余 ${FREE_GB}G）"
  fi
else
  warn "无法获取项目磁盘空间"
fi

# 目录准备
for dir in "$LOG_DIR" "$BACKUP_DIR"; do
  if mkdir -p "$dir" 2>/dev/null; then
    pass "目录就绪: $dir"
  else
    fail "无法创建目录: $dir"
  fi
done

# ---------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------
echo ""
log_info "============================================================"
log_info " 环境检查汇总: 通过 $PASS_COUNT 项 / 失败 $FAIL_COUNT 项 / 警告 $WARN_COUNT 项"
log_info " 日志文件: $LOG_FILE"
log_info "============================================================"

if [ "$FAIL_COUNT" -gt 0 ]; then
  if [ "${STRICT_MODE:-0}" = "1" ]; then
    die "存在 $FAIL_COUNT 项检查失败（STRICT_MODE=1 终止执行）"
  fi
  log_warn "存在失败项，但非严格模式，继续执行。如需失败即终止请设置 STRICT_MODE=1"
  exit 1
fi

exit 0
