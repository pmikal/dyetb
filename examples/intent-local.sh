#!/usr/bin/env bash
# Run in a clean project checkout with the original spec supplied separately.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
: "${DYETB_MODEL:?set DYETB_MODEL to the name of the local model}"
: "${1:?usage: intent-local.sh SPEC_FILE NEW_OUTPUT_DIR}"
: "${2:?supply a fresh output directory}"
judge=$(python -c 'import shlex,sys; print(shlex.join([sys.executable, "-I", sys.argv[1]]))' "$here/intent_adapter.py")
spec=$1
out=$2
set --
if [[ -n "${DYETB_TASKS:-}" ]]; then set -- "$@" --tasks "$DYETB_TASKS"; fi
if [[ -n "${DYETB_CONTEXT:-}" ]]; then
  set -- "$@" --base "${DYETB_BASE:?provide the pre-change revision}" --context "$DYETB_CONTEXT"
fi
exec dyetb auto-intent "$spec" --path . --image "${DYETB_IMAGE:-dyetb-sandbox:local}" \
  --out "$out" --budget "${DYETB_BUDGET:-5m}" --attempts 2 --judge "$judge" \
  "$@" --command python -I "$here/intent_adapter.py"
