#!/bin/sh
# Parallel screening: with three workers the three screening runs run at once, each in its own copy of
# the repo; the verdicts, the tests set aside and the screening cache equal one worker's, in less time.
# Runs inside dyetb-tool:1. Usage: check_parallel_screen_case.sh OUTDIR
O="$1"; mkdir -p "$O"
for j in 1 3; do
  sh /h/parallel_screen_case/make_repo.sh /tmp/ps$j /tmp/ps-count$j >/dev/null
  cd /tmp/ps$j
  python -m dyetb warm --jobs $j --cache-dir /tmp/ps-cache$j --budget 10m --json "$O/warm$j.json" > "$O/warm$j.txt" 2> "$O/warm$j.err"
  rm -f /tmp/ps-count$j
  python -m dyetb check --all --no-cache --jobs $j --budget 10m --json "$O/check$j.json" > "$O/check$j.txt" 2> "$O/check$j.err"
done
python /h/check_parallel_screen_case.py "$O"
