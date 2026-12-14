#!/bin/sh
# Save before the limit: dyetb warm stops its work --stop-before (default 10% of the budget) before
# the budget ends, says so, keeps its progress, and the next warm-up resumes. Uses the warm progress
# case's repo (eight test files of one 1.2 s test). Runs inside dyetb-tool:1. Usage: check_stop_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/warm_progress_case/make_repo.sh /tmp/stc >/dev/null && cd /tmp/stc
python -m dyetb warm --cache-dir /tmp/st1 --budget 20s --json "$O/default.json" > "$O/default.txt" 2> "$O/default.err"; echo $? > "$O/default.exit"
python -m dyetb warm --cache-dir /tmp/st2 --budget 20s --stop-before 0.15 --json "$O/nine.json" > "$O/nine.txt" 2> "$O/nine.err"; echo $? > "$O/nine.exit"
python -m dyetb warm --cache-dir /tmp/st2 --budget 5m --json "$O/resumed.json" > "$O/resumed.txt" 2> "$O/resumed.err"; echo $? > "$O/resumed.exit"
python -m dyetb warm --cache-dir /tmp/st3 --budget 2m --stop-before 30s --quiet --json "$O/units.json" > /dev/null 2>&1
python -m dyetb check --all --no-cache --budget 2m --quiet --json "$O/check.json" > /dev/null 2>&1
python /h/check_stop_case.py "$O"
