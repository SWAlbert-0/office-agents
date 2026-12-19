#!/usr/bin/env bash
# Git Bash or Bash, run from the repository root. No published ports or existing workspaces.
set +x
set -euo pipefail
[[ -f scripts/flash.compose.yaml && -f office_flow/gateway.py ]] || exit 2
unset flash_key
case "${1:-}" in
  --live)
    export FLASH_ENDPOINT=https://api.minimax.cn/v1 FLASH_MODEL=DeepSeek-Flash FLASH_NETWORK=bridge
    flash_key=${OFFICE_API_KEY:-}
    if [[ -z $flash_key && -t 0 ]]; then
      read -r -s -p 'MiniMax M Plan key (hidden): ' flash_key
      printf '\n'
    fi
    if [[ -z $flash_key || $flash_key =~ [[:space:]] ]]; then
      printf 'Missing or invalid OFFICE_API_KEY. No model requests sent.\n' >&2
      exit 2
    fi
    ;;
  --preflight)
    export FLASH_ENDPOINT=http://127.0.0.1:19231/v1 FLASH_MODEL=offline-fixture FLASH_NETWORK=none
    flash_key=local-fixture
    ;;
  *) printf 'Usage: bash scripts/check_flash.sh --preflight | --live [probe tech admin mixed section selection]\n'; exit 2 ;;
esac
shift
unset OFFICE_API_KEY
export MSYS_NO_PATHCONV=1
mkdir -p .runtime
FLASH_RUN=$(mktemp -d .runtime/flash-"$FLASH_MODEL"-XXXXXXXX)
export FLASH_RUN
project="officetest${FLASH_RUN##*-}"
project=${project,,}
compose=(docker compose --project-name "$project" -f compose.yaml -f scripts/flash.compose.yaml)
printf 'Mode %s | output %s\n' "$FLASH_MODEL" "$FLASH_RUN"
"${compose[@]}" config --quiet
[[ -z $("${compose[@]}" ps --all --quiet) ]] || exit 2
cleanup() { "${compose[@]}" down --volumes --rmi local --timeout 10; }
trap cleanup EXIT
trap 'exit 130' INT TERM
"${compose[@]}" build --quiet gateway api
"${compose[@]}" up -d --no-build gateway
printf '%s\n' "$flash_key" | "${compose[@]}" exec -T gateway sh -ec 'for i in $(seq 50); do if [ -p /tmp/office-input ]; then exec cat > /tmp/office-input; fi; sleep 0.1; done; exit 1'
unset flash_key
"${compose[@]}" up -d --no-build --wait --wait-timeout 300 api
if [[ $FLASH_MODEL == offline-fixture ]]; then
  "${compose[@]}" exec -Td api python /checks/flash_fixture.py
fi
"${compose[@]}" exec -T -e PYTHONPATH=/app api timeout 2600s python /checks/check_flash.py "$@"
