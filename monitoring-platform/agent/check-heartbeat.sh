#!/usr/bin/env bash
set -euo pipefail

: "${HEARTBEAT_URL:?Set HEARTBEAT_URL to the monitoring server /heartbeat endpoint}"
: "${NOTIFY_URL:?Set NOTIFY_URL to an independent JSON notification gateway}"
state="${STATE_DIR:-$HOME/.monitor-heartbeat}"
mkdir -p "$state"
exec 9>"$state/lock"
flock -n 9 || exit 0
threshold=${HEARTBEAT_FAILURES:-2}
[[ "$threshold" =~ ^[1-9][0-9]*$ ]] || exit 2
command -v python3 >/dev/null || exit 2
result=0
response=$(curl -s --max-time 8 -w $'\n%{http_code}' "$HEARTBEAT_URL") || result=$?
code=${response##*$'\n'}
if [[ $result == 28 ]]; then
  reason=timeout
elif [[ $result != 0 ]]; then
  reason=network
elif [[ $code == 503 ]]; then
  reason=expired
elif [[ $code != 200 ]]; then
  reason="http_$code"
elif python3 -c 'import json,sys; data=json.load(sys.stdin); sys.exit(not isinstance(data,dict) or data.get("status")!="ok")' <<< "${response%$'\n'*}" 2>/dev/null; then
  reason=ok
else
  reason=invalid_response
fi
if [[ $reason == ok ]]; then
  echo 0 > "$state/failures"
  status=resolved
else
  count=$(cat "$state/failures" 2>/dev/null || echo 0)
  [[ $count =~ ^[0-9]+$ ]] || count=0
  count=$((count+1))
  echo "$count" > "$state/failures"
  echo "心跳失败：$reason ($count/$threshold)" >&2
  (( count >= threshold )) || exit 1
  status=firing
fi
previous=resolved
if [[ -f "$state/status" ]]; then
  previous=$(cat "$state/status")
fi
if [[ "$previous" != "$status" ]]; then
  receipt=$(curl -s --max-time 10 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
    --data "{\"alertname\":\"MonitoringHeartbeatMissing\",\"status\":\"$status\",\"reason\":\"$reason\"}" "$NOTIFY_URL")
  [[ $receipt == 2?? ]] || exit 2
  echo "$status" > "$state/status.tmp"
  mv "$state/status.tmp" "$state/status"
fi
[[ "$status" == resolved ]]
