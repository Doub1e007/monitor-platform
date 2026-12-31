#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
unset PROJECT_ROOT BACKUP_DIR LOG_DIR LOCK_DIR SCRIPT_DIR BACKUP_DISABLE_REMOTE BACKUP_REMOTE_DIR BACKUP_REMOTE_HOST
workspace=$(mktemp -d)
trap 'rm -rf "$workspace"' EXIT
cp -R deploy inspection trading agent prometheus grafana webhook nginx blackbox promtail alloy standby loki alertmanager docker-compose.yml .env.example "$workspace/"
cd "$workspace"
find deploy agent -name '*.sh' -exec sed -i 's/\r$//' {} +
rm -f prometheus/textfile/backup.prom
docker() {
  if [[ "$*" == 'compose config --format json' ]]; then
    echo '{"services":{"webhook-receiver":{"environment":{"DEPLOY_ENV":"demo"}}}}'
  fi
  return 0
}
curl() { [[ "$*" != *9090* ]]; }
sleep() { :; }
export -f docker curl sleep
if STRICT_MODE=1 SKIP_ENV_CHECK=1 bash deploy/deploy.sh > deploy.out 2>&1; then exit 1; fi
grep '部署未通过就绪检查: prometheus' deploy.out || { cat deploy.out; exit 1; }
ssh() {
  if [[ ${FAIL_SSH:-0} == 1 ]]; then return 1; fi
  bash -c "${!#}"
}
scp() {
  local dest=${!#} src=${@: -2:1}
  cp "$src" "${dest#*:}"
  if [[ ${CORRUPT:-0} == 1 ]]; then echo damaged >> "${dest#*:}"; fi
}
export -f ssh scp
backup() { bash deploy/backup.sh "$@" > backup.out 2>&1; }
state=prometheus/textfile/backup.prom
backup || { cat backup.out; exit 1; }
grep -x 'monitoring_backup_remote_enabled 0' "$state"
export BACKUP_REMOTE_HOST=mock
if backup; then exit 1; fi
export BACKUP_REMOTE_DIR="$PWD/remote"
backup || { cat backup.out; exit 1; }
grep -x 'monitoring_backup_remote_success 1' "$state"
previous=$(grep remote_last "$state")
if FAIL_SSH=1 backup; then exit 1; fi
grep -x 'monitoring_backup_local_success 1' "$state"
grep -x 'monitoring_backup_remote_success 0' "$state"
grep -x "$previous" "$state"
if CORRUPT=1 backup; then exit 1; fi
grep -x 'monitoring_backup_remote_success 0' "$state"
if BACKUP_REMOTE_HOST='' BACKUP_REMOTE_DIR='' backup; then exit 1; fi
backup || { cat backup.out; exit 1; }
grep -x 'monitoring_backup_remote_success 1' "$state"
BACKUP_DIR="$PWD/remote" RESTORE_DIR="$PWD/restored" backup --restore || { cat backup.out; exit 1; }
for file in docker-compose.yml deploy/deploy.sh webhook/server.py inspection/main.py trading/engine.py trading/profile.json prometheus/inventory.json blackbox/config.yml; do
  cmp "$file" "restored/$file"
done
(cd restored && python3 -B -m trading --scenario healthy --strict > /dev/null)
if bash deploy/monitor.sh trading --scenario dual_writer --strict > /dev/null; then exit 1; fi
test ! -e restored/prometheus/textfile/backup.prom
if BACKUP_DIR="$PWD/remote" RESTORE_DIR="$PWD/restored" backup --restore; then exit 1; fi
if BACKUP_DIR="$PWD/remote" backup --restore; then exit 1; fi
for digest in remote/*.sha256; do echo invalid > "$digest"; done
if BACKUP_DIR="$PWD/remote" RESTORE_DIR="$PWD/damaged" backup --restore; then exit 1; fi
test ! -e damaged/docker-compose.yml
echo 'PASS deployment failure, backup status, remote checksum and restore'
