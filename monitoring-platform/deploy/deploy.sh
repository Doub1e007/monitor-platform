#!/usr/bin/env bash
# =====================================================================
# 自动部署脚本
#
# 功能：
#   1. 环境预检（复用 check_env.sh 检查逻辑，失败可终止）
#   2. 准备运行目录 / 环境变量 / 日志目录
#   3. 拉取镜像
#   4. 启动全部服务（docker compose up -d）
#   5. 服务健康检查（等待就绪）
#   6. 输出访问入口与运维提示
#
# 用法：
#   bash deploy/deploy.sh                 # 标准部署（推荐）
#   STRICT_MODE=1 bash deploy/deploy.sh   # 环境检查失败即终止
#   SKIP_ENV_CHECK=1 bash deploy/deploy.sh  # 跳过环境检查
#
# 退出码：成功 0；失败 1
# =====================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "$SCRIPT_DIR/lib/common.sh"

init_log
acquire_lock "deploy"

log_info "============================================================"
log_info " 监控平台自动部署"
log_info " 时间: $(date '+%F %T %Z')  |  项目: $PROJECT_ROOT"
log_info "============================================================"

# ---------------------------------------------------------------------
# 1. 环境预检
# ---------------------------------------------------------------------
log_step "[1/6] 环境预检"

if [ "${SKIP_ENV_CHECK:-0}" = "1" ]; then
  log_warn "SKIP_ENV_CHECK=1，跳过环境检查"
else
  STRICT_MODE="${STRICT_MODE:-0}" bash "$SCRIPT_DIR/check_env.sh" || {
    if [ "${STRICT_MODE:-0}" = "1" ]; then
      die "环境检查失败（STRICT_MODE=1），部署终止"
    fi
    log_warn "环境检查存在失败项（非严格模式），继续部署"
  }
fi

# ---------------------------------------------------------------------
# 2. 部署前置准备
# ---------------------------------------------------------------------
log_step "[2/6] 部署前置准备"
require_cmd python3 "同步主机清单需要 Python 3.8+"
python3 "$SCRIPT_DIR/inventory.py"

# 关键命令检查
require_cmd docker "未安装 Docker"
COMPOSE_CMD="$(detect_compose_cmd)"
[ -n "$COMPOSE_CMD" ] || die "未检测到 Docker Compose（docker compose 或 docker-compose）"

# 编排文件
COMPOSE_FILE="$PROJECT_ROOT/docker-compose.yml"
[ -f "$COMPOSE_FILE" ] || die "未找到编排文件: $COMPOSE_FILE"

# 运行目录
for dir in "$LOG_DIR" "$BACKUP_DIR"; do
  mkdir -p "$dir"
done

# 环境变量：.env 不存在时从模板生成
ENV_FILE="$PROJECT_ROOT/.env"
ENV_TEMPLATE="$PROJECT_ROOT/.env.example"
if [ -f "$ENV_FILE" ]; then
  log_info "已存在 .env，沿用现有配置"
else
  if [ -f "$ENV_TEMPLATE" ]; then
    cp "$ENV_TEMPLATE" "$ENV_FILE"
    log_warn "已从 .env.example 生成 .env（默认 Grafana 密码为 admin123，生产环境请立即修改！）"
  else
    log_warn "未找到 .env.example，使用编排内置默认值"
  fi
fi

# 校验编排配置
if ! (cd "$PROJECT_ROOT" && $COMPOSE_CMD config -q); then
  die "docker-compose.yml 配置校验失败"
fi
log_info "docker-compose.yml 配置校验通过"

# ---------------------------------------------------------------------
# 3. 拉取镜像
# ---------------------------------------------------------------------
log_step "[3/6] 拉取服务镜像（首次部署或镜像更新时耗时较长）"

if ! (cd "$PROJECT_ROOT" && $COMPOSE_CMD pull 2>&1 | tee -a "$LOG_FILE"); then
  die "镜像拉取失败，请检查网络 / Docker 仓库访问"
fi

# ---------------------------------------------------------------------
# 4. 启动服务
# ---------------------------------------------------------------------
log_step "[4/6] 启动全部服务"

if ! (cd "$PROJECT_ROOT" && $COMPOSE_CMD up -d --remove-orphans 2>&1 | tee -a "$LOG_FILE"); then
  die "服务启动失败，请查看上方日志"
fi

# ---------------------------------------------------------------------
# 5. 健康检查
# ---------------------------------------------------------------------
log_step "[5/6] 服务健康检查"

sleep 3   # 给容器初始化留出时间
FAILED_SERVICES=()
for entry in "${HEALTH_URLS[@]}"; do
  svc="${entry%%|*}"
  url="${entry#*|}"
  if wait_http "$svc" "$url" 30 2; then
    :
  else
    FAILED_SERVICES+=("$svc")
    log_warn "服务 $svc 未就绪（可稍后执行 bash deploy/health_check.sh 复查）"
  fi
done

# ---------------------------------------------------------------------
# 6. 输出结果
# ---------------------------------------------------------------------
log_step "[6/6] 部署结果"

if [ "${#FAILED_SERVICES[@]}" -gt 0 ]; then
  die "部署未通过就绪检查: ${FAILED_SERVICES[*]}。请检查 docker compose logs --tail=50 ${FAILED_SERVICES[*]}"
fi
python3 "$SCRIPT_DIR/readiness.py" 2>&1 | tee -a "$LOG_FILE" || die "部署未通过指标验收"
log_info "全部服务已就绪，采集和查询通过 ✔"

echo ""
log_info "============================================================"
log_info " 服务访问入口"
log_info "  Grafana     : http://<服务器IP>:3000   （admin / 见 .env）"
log_info "  Prometheus  : http://<服务器IP>:9090"
log_info "  Alertmanager: http://<服务器IP>:9093"
log_info "  Loki        : http://<服务器IP>:3100/ready"
log_info "  Promtail    : http://<服务器IP>:9080/targets"
log_info "  NodeExporter: http://<服务器IP>:9100/metrics"
log_info "  cAdvisor    : http://<服务器IP>:8080/metrics"
log_info "  Nginx 示例  : http://<服务器IP>:8081"
log_info "  Webhook接收 : http://<服务器IP>:5001"
log_info "------------------------------------------------------------"
log_info " 常用运维命令:"
log_info "   健康检查   bash deploy/health_check.sh"
log_info "   启动服务   bash deploy/start.sh"
log_info "   备份配置   bash deploy/backup.sh"
log_info "   一键运维   bash deploy/monitor.sh"
log_info "============================================================"
log_info "部署完成。日志: $LOG_FILE"

exit 0
