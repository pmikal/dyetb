#!/usr/bin/env bash
# dyetb GitHub Action, the run step. Runs dyetb check (or warm), never fails on findings.
# Writes $DYETB_OUT/{report.json,report.txt,progress.log,status.json} and step outputs
# exit-code, kind, findings, report. kind is one of: clean, findings, budget, nothing_judged,
# could_not_run, crashed, warm. In warm mode, budget means the warm-up was cut short: its finished
# parts are saved, and the next warm-up continues from there. Warm mode also streams dyetb's progress
# to the job log and writes the summary, with dyetb cache-status, to the job summary page.
set -u
OUT="$DYETB_OUT"; mkdir -p "$OUT"
export TMPDIR="$RUNNER_TEMP/dyetb-tmp"; mkdir -p "$TMPDIR"     # kept logs land here
P="${DYETB_PATH:-.}"
echo "dyetb: path=$P mode=$DYETB_MODE budget=$DYETB_BUDGET base=${DYETB_BASE:-<none>} PYTEST_ADDOPTS=${PYTEST_ADDOPTS:-<none>}"

args=()
if [ "$DYETB_MODE" = warm ]; then
  cmd=(python -m dyetb warm "$P" --budget "$DYETB_BUDGET" --json "$OUT/report.json" --times-report "$OUT/mapping-times.txt")
  [ -n "${DYETB_STOP_BEFORE:-}" ] && cmd+=(--stop-before "$DYETB_STOP_BEFORE")
else
  # The base. Given: the `base` input. Default on a pull request: the first parent of the merge commit
  # actions/checkout checks out (exact: the base branch as merged), else the event's base sha. The event's
  # base sha alone is not enough: it is not updated when the base branch moves, while the merge commit is.
  B="${DYETB_BASE:-}"; HOW="the base input"
  if [ -z "$B" ]; then
    parents=$(git -C "$P" cat-file -p HEAD 2>/dev/null | awk '/^parent /{print $2}')
    if [ "$(echo "$parents" | grep -c .)" = 2 ] && [ -n "${DYETB_PR_BASE_SHA:-}" ]; then
      B=$(echo "$parents" | head -1); HOW="the pull request's base, first parent of the merge commit"
    elif [ -n "${DYETB_PR_BASE_SHA:-}" ]; then
      B="$DYETB_PR_BASE_SHA"; HOW="the pull request's base sha"
    fi
  fi
  if [ -n "$B" ]; then
    # a shallow checkout may not hold the base: fetch just that commit (a sha or a branch name)
    if ! git -C "$P" cat-file -e "${B}^{commit}" 2>/dev/null; then
      if git -C "$P" fetch --no-tags --quiet --depth=1 origin "$B"; then B=$(git -C "$P" rev-parse FETCH_HEAD)
      else echo "dyetb: could not fetch the base $B"; fi
    fi
    echo "dyetb: base ${DYETB_BASE:-<default>} -> $B ($HOW)"
    args=(--base "$B")
  else
    HOW="dyetb's default (merge base with main, else the last commit)"
  fi
  cmd=(python -m dyetb check "$P" "${args[@]}" --budget "$DYETB_BUDGET" --json "$OUT/report.json")
  [ -n "${DYETB_STOP_BEFORE:-}" ] && cmd+=(--stop-before "$DYETB_STOP_BEFORE")
  [ -n "${DYETB_MAP_SHARE:-}" ] && cmd+=(--map-share "$DYETB_MAP_SHARE")
fi
t0=$(date +%s)
if [ "$DYETB_MODE" = warm ]; then
  # progress lines go to the job log as they come, and to progress.log
  "${cmd[@]}" > "$OUT/report.txt" 2> >(tee "$OUT/progress.log" >&2); rc=$?
  wait
else
  "${cmd[@]}" > "$OUT/report.txt" 2> "$OUT/progress.log"; rc=$?
fi
t1=$(date +%s)
cat "$OUT/report.txt"
if [ "$DYETB_MODE" = warm ]; then
  python -m dyetb cache-status "$P" --json "$OUT/cache-status.json" > "$OUT/cache-status.txt" 2>&1
  cat "$OUT/cache-status.txt"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    {
      echo "## dyetb warm-up"
      echo
      echo '```'
      grep -v '^dyetb cannot tell' "$OUT/report.txt" | sed -e '/^$/d'
      echo '```'
      echo
      echo "### Cache status"
      echo
      echo '```'
      cat "$OUT/cache-status.txt"
      echo '```'
      echo
      echo "dyetb wall time: $((t1 - t0)) s. The progress log is in the artifact (progress.log)."
    } >> "$GITHUB_STEP_SUMMARY"
  fi
fi

# A Python traceback also exits 1, like findings: findings only when the JSON report says exit 1.
kind=$(python - "$OUT" "$rc" "$DYETB_MODE" <<'PY'
import json, os, sys
out, rc, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3]
rep = None
try:
    rep = json.load(open(os.path.join(out, "report.json")))
except (OSError, ValueError):
    pass
same = rep is not None and rep.get("exit") == rc
if mode == "warm":
    kind = "warm" if rc == 0 and same else ("budget" if rc == 3 and same else ("could_not_run" if rc == 2 else "crashed"))
else:
    kind = {0: "clean", 1: "findings", 3: "budget", 4: "nothing_judged"}.get(rc) if same else None
    if kind is None:
        kind = "could_not_run" if rc == 2 else "crashed"
print(kind)
PY
)
findings=$(python -c "import json,sys;print(len(json.load(open(sys.argv[1])).get('findings',[])))" "$OUT/report.json" 2>/dev/null || echo 0)

# keep dyetb's own logs when it kept them (exit 2 or more, or a crash)
for d in "$TMPDIR"/*/; do
  [ -d "$d/logs" ] && mkdir -p "$OUT/kept-logs" && cp -r "$d/logs" "$OUT/kept-logs/$(basename "$d")"
done
python - "$OUT/status.json" "$rc" "$kind" "$((t1 - t0))" "$DYETB_MODE" "${HOW:-}" <<'PY'
import json, sys
p, rc, kind, wall, mode, how = sys.argv[1:7]
json.dump({"exit": int(rc), "kind": kind, "wall_s": int(wall), "mode": mode, "base_how": how}, open(p, "w"))
PY
{ echo "exit-code=$rc"; echo "kind=$kind"; echo "findings=$findings"; echo "report=$OUT/report.json"; } >> "$GITHUB_OUTPUT"
echo "dyetb: exit $rc ($kind), $findings findings, dyetb wall $((t1 - t0))s"
exit 0
