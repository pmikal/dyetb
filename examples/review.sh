#!/usr/bin/env bash
# Run in the consuming repository. Only download artifacts from the selected workflow.
set -euo pipefail
umask 077
dir=${1:-.dyetb/observations}
workflow=${WORKFLOW:-dyetb.yml}
mkdir -p "$dir"
limit=${LIMIT:-1000}
[[ "$limit" =~ ^[1-9][0-9]*$ ]] || exit 2
set --
if [[ -n "${SINCE:-}" ]]; then set -- --created ">=$SINCE"; fi
runs=$(gh run list "$@" --workflow "$workflow" --event pull_request --status completed \
  --limit "$limit" --json databaseId,attempt --jq '.[] | [.databaseId,.attempt] | @tsv')
missing=0
count=$(printf '%s\n' "$runs" | grep -c . || true)
if ((count >= limit)); then
  echo "Run limit reached. The inventory may be incomplete. Use a smaller time window or increase LIMIT." >&2
fi
while read -r run attempt; do
  [[ -n "$run" ]] || continue
  target="$dir/$run-$attempt"
  patterns=(-p "dyetb-*-$run-$attempt-metrics")
  if [[ "${DETAILS:-0}" == 1 ]]; then
    patterns+=(-p "dyetb-*-$run-$attempt-details")
  fi
  if [[ -f "$target/.fetched-${DETAILS:-0}" ]]; then continue; fi
  if gh run download "$run" "${patterns[@]}" --dir "$target" &&
      [[ -n "$(find "$target" -name metrics.json -print -quit)" ]]; then
    touch "$target/.fetched-${DETAILS:-0}"
  else
    echo "Missing observation for GitHub run $run attempt $attempt" >&2
    missing=$((missing+1))
  fi
done <<< "$runs"
set -- "$dir" --json "$dir/summary.json"
if [[ "${DETAILS:-0}" == 1 ]]; then set -- "$@" --details; fi
result=0
if [[ -n "${SINCE:-}" ]]; then
  dyetb reconcile "$dir" --since "$SINCE" --json "$dir/inventory.json" || result=$?
fi
dyetb summary "$@"
echo "$missing completed GitHub runs without metrics in this window"
if ((result != 0)); then exit "$result"; fi
exit "$((missing > 0 || count >= limit))"
