#!/usr/bin/env bash
# One disposable personal workspace for the real browser demonstration. Never reuse a regular data directory.
set +x
set -euo pipefail
[[ -f scripts/course.compose.yaml && -f compose.yaml ]] || exit 2
export COURSE_PORT=${1:-18092}
[[ $COURSE_PORT =~ ^[0-9]{4,5}$ && $COURSE_PORT -lt 65536 ]] || exit 2
key=${OFFICE_API_KEY:-}
unset OFFICE_API_KEY
if [[ -z $key && -t 0 ]]; then read -rs -p 'MiniMax M Plan key (hidden): ' key; printf '\n'; fi
[[ -n $key && ! $key =~ [[:space:]] ]] || exit 2
export MSYS_NO_PATHCONV=1 FLASH_ENDPOINT=https://api.minimax.cn/v1 FLASH_MODEL=DeepSeek-Flash FLASH_NETWORK=bridge
mkdir -p .runtime
FLASH_RUN=$(mktemp -d .runtime/course-XXXXXXXX)
export FLASH_RUN
project=course${FLASH_RUN##*-}
compose=(docker compose --project-name "${project,,}" -f compose.yaml -f scripts/flash.compose.yaml -f scripts/course.compose.yaml)
"${compose[@]}" config --quiet
[[ -z $("${compose[@]}" ps --all --quiet) ]] || exit 2
cleanup() { "${compose[@]}" down --volumes --rmi local --timeout 10; }
trap cleanup EXIT
printf 'Session %s project %s\n' "$FLASH_RUN" "${project,,}"
"${compose[@]}" build --quiet gateway api
"${compose[@]}" up -d --no-build gateway
printf '%s\n' "$key" | "${compose[@]}" exec -T gateway sh -ec 'for i in $(seq 50); do if test -p /tmp/office-input; then exec cat > /tmp/office-input; fi; sleep 1; done; exit 1'
unset key
"${compose[@]}" up -d --no-build --wait --wait-timeout 300 api
"${compose[@]}" exec -T -e PYTHONPATH=/app:/checks api python -c 'from time import sleep;from urllib.request import urlopen;import json
for i in range(60):
 try:
  d=json.load(urlopen("http://127.0.0.1:8000/api/inference",timeout=2));assert d["available"] and d["provider"]=="online" and d["model"]=="DeepSeek-Flash" and d["tools"];break
 except OSError:sleep(.25)
else:raise SystemExit("Application not ready")'
node -e 'fetch("http://127.0.0.1:"+process.env.COURSE_PORT+"/api/inference",{redirect:"error",signal:AbortSignal.timeout(8000)}).then(r=>r.json()).then(d=>{if(!d.available||!d.tools||d.model!=="DeepSeek-Flash")process.exit(1)})'
printf 'Ready http://127.0.0.1:%s/\n' "$COURSE_PORT"
"${compose[@]}" exec -T api python -u /checks/stability.py --api-port 8000 --minutes 30 --interval 30 > "$FLASH_RUN/stability.jsonl" && rc=0 || rc=$?
printf 'Stability exit %s\n' "$rc"
"${compose[@]}" exec -T -e PYTHONPATH=/app:/checks api python /checks/course_evidence.py
exit "$rc"
