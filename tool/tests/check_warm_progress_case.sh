#!/bin/sh
# Warm-up progress: a warm-up cut by a tiny budget, then resumed. Both runs report progress; the
# second finishes; cache-status says how complete the cache is after each.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_warm_progress_case.sh OUTDIR
O="$1"; mkdir -p "$O"
# one mapping job: the cut point depends on it (parallel cut and resume: check_parallel_case.sh)
export DYETB_JOBS=1
sh /h/warm_progress_case/make_repo.sh /tmp/wpc && cd /tmp/wpc
python -m dyetb warm --budget 10s --json "$O/warm1.json" > "$O/warm1.txt" 2> "$O/warm1.err"; echo "$?" > "$O/warm1.exit"
python -m dyetb cache-status --json "$O/status1.json" > "$O/status1.txt" 2>&1; echo "$?" > "$O/status1.exit"
python -m dyetb warm --budget 5m --json "$O/warm2.json" > "$O/warm2.txt" 2> "$O/warm2.err"; echo "$?" > "$O/warm2.exit"
python -m dyetb cache-status --json "$O/status2.json" > "$O/status2.txt" 2>&1; echo "$?" > "$O/status2.exit"
python /h/check_warm_progress_case.py "$O"
# The Action's warm mode (action/run.sh, mounted at /action when given): the same cut and resume,
# with the summary written to the job log and the job summary page
if [ -f /action/run.sh ] && command -v bash >/dev/null; then
  sh /h/warm_progress_case/make_repo.sh /tmp/wpa >/dev/null && cd /tmp/wpa
  for leg in 1 2; do
    b=10s; [ $leg = 2 ] && b=5m
    # the runner's temp folder stays on the container's own disk (pytest's capture files need it)
    R=/tmp/runner$leg; mkdir -p "$R/rt" "$O/action$leg"; : > "$R/summary.md"; : > "$R/output.txt"
    RUNNER_TEMP="$R/rt" DYETB_OUT="$R/out" DYETB_MODE=warm DYETB_PATH=. DYETB_BUDGET=$b \
      GITHUB_OUTPUT="$R/output.txt" GITHUB_STEP_SUMMARY="$R/summary.md" \
      bash /action/run.sh > "$O/action$leg/joblog.txt" 2>&1
    cp "$R/summary.md" "$R/output.txt" "$O/action$leg/"; cp -r "$R/out" "$O/action$leg/out"
  done
  python /h/check_warm_progress_case.py "$O" action
fi
