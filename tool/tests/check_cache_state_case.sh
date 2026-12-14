#!/bin/sh
# Every check result states the cache state: cold, partial with percent, complete, off, or not
# needed; with a cold or partial cache and nothing judged, the first line says so. Uses the warm
# progress case's repo (eight test files of one 1.2 s test). Runs inside dyetb-tool:1, with the
# Action at /action. Usage: check_cache_state_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/warm_progress_case/make_repo.sh /tmp/csr >/dev/null && cd /tmp/csr
CK="python -m dyetb check --all --quiet"
$CK --cache-dir /tmp/cs-cold --budget 6s --json "$O/cold.json" > "$O/cold.txt" 2>&1; echo $? > "$O/cold.exit"
python -m dyetb warm --cache-dir /tmp/cs-part --budget 8s --quiet > /dev/null 2>&1
$CK --cache-dir /tmp/cs-part --budget 6s --json "$O/partial.json" > "$O/partial.txt" 2>&1; echo $? > "$O/partial.exit"
python -m dyetb warm --cache-dir /tmp/cs-full --budget 5m --quiet > /dev/null 2>&1
$CK --cache-dir /tmp/cs-full --budget 5m --json "$O/complete.json" > "$O/complete.txt" 2>&1; echo $? > "$O/complete.exit"
$CK --no-cache --budget 5m --json "$O/off.json" > "$O/off.txt" 2>&1; echo $? > "$O/off.exit"
python -m dyetb check --base HEAD --quiet --cache-dir /tmp/cs-full --json "$O/none.json" > "$O/none.txt" 2>&1; echo $? > "$O/none.exit"
# the Action's comment for the cold run
mkdir -p "$O/action-cold" && cp "$O/cold.json" "$O/action-cold/report.json" && cp "$O/cold.txt" "$O/action-cold/report.txt"
echo '{"kind": "budget", "exit": 3}' > "$O/action-cold/status.json"
DYETB_OUT="$O/action-cold" DYETB_BUDGET=6s python -c "import sys; sys.path.insert(0, '/action'); import comment; L, k = comment.render(); print('\n'.join(L))" > "$O/action-cold/comment.md" 2>&1
python /h/check_cache_state_case.py "$O"
