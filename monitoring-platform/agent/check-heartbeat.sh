#!/usr/bin/env bash
set -euo pipefail

: "${HEARTBEAT_URL:?Set HEARTBEAT_URL to the monitoring server /heartbeat endpoint}"
: "${NOTIFY_URL:?Set NOTIFY_URL to an independent JSON notification gateway}"
state="${STATE_DIR:-$HOME/.monitor-heartbeat}"
mkdir -p "$state"
exec 9>"$state/lock"
flock -n 9 || exit 0
if curl -fsS --max-time 8 "$HEARTBEAT_URL" | grep -Fxq '{"status":"ok"}'; then
  status=resolved
else
  status=firing
fi
previous=resolved
if [[ -f "$state/status" ]]; then
  previous=$(cat "$state/status")
fi
if [[ "$previous" != "$status" ]]; then
  curl -fsS --max-time 10 -H 'Content-Type: application/json' \
    --data "{\"alertname\":\"MonitoringHeartbeatMissing\",\"status\":\"$status\"}" "$NOTIFY_URL" >/dev/null
  echo "$status" > "$state/status"
fi
[[ "$status" == resolved ]]
