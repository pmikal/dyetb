#!/bin/sh
# Deferred test files and per-file mapping times. Runs inside dyetb-tool:1. Usage: check_defer_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/defer_case/make_repo.sh /tmp/dcr >/dev/null && cd /tmp/dcr
C="--cache-dir /tmp/dc-cache --jobs 1"
python -m dyetb warm $C --defer-slowest 1 --defer "tests/nothing_*.py" --times-report "$O/times1.json" --budget 5m \
  --json "$O/warm1.json" > "$O/warm1.txt" 2> "$O/warm1.err"; echo $? > "$O/warm1.exit"
cp /tmp/dc-cache/warm/mapping-times.txt "$O/times1.txt" 2>/dev/null
cp /tmp/dc-cache/warm/deferred.json "$O/deferred1.json" 2>/dev/null
python -m dyetb check --all $C --budget 5m --json "$O/check1.json" > "$O/check1.txt" 2> "$O/check1.err"; echo $? > "$O/check1.exit"
python -m dyetb warm $C --budget 5m --json "$O/warm2.json" > "$O/warm2.txt" 2> "$O/warm2.err"; echo $? > "$O/warm2.exit"
cp /tmp/dc-cache/warm/deferred.json "$O/deferred2.json" 2>/dev/null
python -m dyetb check --all $C --budget 5m --json "$O/check2.json" > "$O/check2.txt" 2> "$O/check2.err"; echo $? > "$O/check2.exit"
python /h/check_defer_case.py "$O"
