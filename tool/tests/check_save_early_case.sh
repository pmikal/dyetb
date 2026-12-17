#!/bin/sh
# Save early: dyetb warm --stop-after map stops once the map is stored, before screening, so a job can
# save the cache then. A warm-up killed from outside during screening loses no map: the copy saved after
# the map step resumes and screens without mapping again. Also the Action's warm mode in two steps
# (action/run.sh, mounted at /action when given). Uses the warm progress case's repo (eight test files of
# one 1.2 s test). Runs inside dyetb-tool:1. Usage: check_save_early_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/warm_progress_case/make_repo.sh /tmp/sec >/dev/null && cd /tmp/sec
python -m dyetb warm --cache-dir /tmp/se1/c --budget 5m --stop-after map --json "$O/map.json" > "$O/map.txt" 2> "$O/map.err"; echo $? > "$O/map.exit"
python -m dyetb cache-status --cache-dir /tmp/se1/c --json "$O/status1.json" > "$O/status1.txt" 2>&1; echo $? > "$O/status1.exit"
cp -r /tmp/se1 /tmp/se-saved           # the save step after the map step
# the screening step, killed from outside after 6 s (a cancelled job)
timeout -s KILL 6 python -m dyetb warm --cache-dir /tmp/se1/c --budget 5m > "$O/killed.txt" 2> "$O/killed.err"; echo $? > "$O/killed.exit"
# the next job restores the saved copy: it maps nothing again and screens
python -m dyetb warm --cache-dir /tmp/se-saved/c --budget 5m --json "$O/resumed.json" > "$O/resumed.txt" 2> "$O/resumed.err"; echo $? > "$O/resumed.exit"
# one warm-up in one step, for the map digest
python -m dyetb warm --cache-dir /tmp/se3/c --budget 5m --quiet --json "$O/single.json" > /dev/null 2>&1
# --stop-after map with a budget that ends during the map: cut as before, exit 3
python -m dyetb warm --cache-dir /tmp/se4/c --budget 8s --stop-before 0s --stop-after map --json "$O/cut.json" > "$O/cut.txt" 2> "$O/cut.err"; echo $? > "$O/cut.exit"
if [ -f /action/run.sh ] && command -v bash >/dev/null; then
  sh /h/warm_progress_case/make_repo.sh /tmp/sea >/dev/null && cd /tmp/sea
  R=/tmp/runner; mkdir -p "$R/rt"; : > "$R/summary.md"
  for leg in map screen; do
    mkdir -p "$O/action-$leg"; : > "$R/output-$leg.txt"
    if [ $leg = map ]; then SA=map; OUTD="$R/rt/dyetb-out/map"; else SA=; OUTD="$R/rt/dyetb-out"; fi
    RUNNER_TEMP="$R/rt" DYETB_OUT="$OUTD" DYETB_MODE=warm DYETB_PATH=. DYETB_BUDGET=5m DYETB_STOP_AFTER=$SA \
      GITHUB_OUTPUT="$R/output-$leg.txt" GITHUB_STEP_SUMMARY="$R/summary.md" \
      bash /action/run.sh > "$O/action-$leg/joblog.txt" 2>&1
    cp "$R/output-$leg.txt" "$O/action-$leg/output.txt"; cp "$OUTD/report.json" "$O/action-$leg/report.json"
  done
  cp "$R/summary.md" "$O/action-summary.md"
fi
python /h/check_save_early_case.py "$O"
