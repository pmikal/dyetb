#!/bin/sh
# Clean exit: when the disk or memory runs out, or dyetb is told to stop, the run ends "not finished"
# (exit 3) with a report that says what ran out, where, and what was used; a run killed outright
# still leaves a JSON result that says it did not finish. Runs inside dyetb-tool:1 with a 24 MB
# /small (tmpfs) and a 400 MB memory limit without swap (regress.sh). Usage: check_resource_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
W="python -m dyetb warm --budget 5m --quiet"
C="python -m dyetb check --all --no-cache --budget 5m --quiet"
sh /h/resource_case/make_repo.sh /tmp/rc >/dev/null && cd /tmp/rc
left() { n=0; for f in /proc/[0-9]*/cmdline; do tr '\0' ' ' < "$f" 2>/dev/null | grep -q 'pytest' && n=$((n+1)); done; echo $n; }

# 0. nothing runs out: an ordinary check
$C --json "$O/plain.json" > "$O/plain.txt" 2>&1; echo $? > "$O/plain.exit"
# 1. free space below the floor
DYETB_MIN_FREE_MB=100000000 $W --cache-dir /tmp/c1 --json "$O/floor.json" > "$O/floor.txt" 2>&1; echo $? > "$O/floor.exit"
# 2. the disk really fills (the work folder is on the 24 MB /small; the floor is off)
TMPDIR=/small DYETB_MIN_FREE_MB=0 RESOURCE_CASE=disk $W --cache-dir /tmp/c2 --json "$O/full.json" > "$O/full.txt" 2>&1; echo $? > "$O/full.exit"
ls -d /small/dyetb-*/repo > "$O/full.left" 2>/dev/null; du -sck /small/dyetb-* 2>/dev/null | tail -1 | cut -f1 > "$O/full.kb"; rm -rf /small/* 2>/dev/null
# 3. the same in a check, the report itself going to the full disk
TMPDIR=/small DYETB_MIN_FREE_MB=0 RESOURCE_CASE=disk $C --json /small/report.json > "$O/full-check.txt" 2>&1; echo $? > "$O/full-check.exit"
cp /small/report.json "$O/full-check.json" 2>/dev/null; rm -rf /small/* 2>/dev/null
# 4. memory: dyetb and its test processes together pass a given limit
RESOURCE_CASE=memory DYETB_MEMORY_LIMIT_MB=150 $W --cache-dir /tmp/c4 --json "$O/mem.json" > "$O/mem.txt" 2>&1; echo $? > "$O/mem.exit"
sleep 1; left > "$O/mem.left"
# 5. memory: the container's own limit (400 MB)
RESOURCE_CASE=memory $C --json "$O/cg.json" > "$O/cg.txt" 2>&1; echo $? > "$O/cg.exit"
sleep 1; left > "$O/cg.left"
# 6. told to stop (SIGTERM, as a job's time limit sends)
RESOURCE_CASE=sleep $W --cache-dir /tmp/c6 --json "$O/term.json" > "$O/term.txt" 2>&1 &
p=$!; sleep 8; kill -TERM $p; wait $p; echo $? > "$O/term.exit"
sleep 1; left > "$O/term.left"
# 7. killed outright: nothing can be caught, the JSON written at the last phase start remains
RESOURCE_CASE=sleep $W --cache-dir /tmp/c7 --json "$O/kill.json" > "$O/kill.txt" 2>&1 &
p=$!; sleep 8; kill -KILL $p; wait $p 2>/dev/null; echo $? > "$O/kill.exit"
for f in /proc/[0-9]*/cmdline; do tr '\0' ' ' < "$f" 2>/dev/null | grep -q pytest && kill -9 "$(echo "$f" | cut -d/ -f3)" 2>/dev/null; done
# 8. after a stopped warm-up, cache-status tells it was not complete
python -m dyetb cache-status --cache-dir /tmp/c6 > "$O/status.txt" 2>&1; echo $? > "$O/status.exit"
python /h/check_resource_case.py "$O"
