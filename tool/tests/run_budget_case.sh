#!/bin/sh
# D-074 item 4 (defects 8, 10, 17): wall time of check and keep against their budgets on the budget
# case. Runs inside dyetb-tool:1. Usage: run_budget_case.sh OUTDIR [BUDGET]
O="$1"; B="${2:-10s}"; mkdir -p "$O"
sh /h/budget_case/make_repo.sh /tmp/bc >/dev/null; cd /tmp/bc
t0=$(date +%s); python -m dyetb check --no-cache --quiet --budget "$B" --json "$O/check.json" > "$O/check.txt" 2>&1; c=$?; t1=$(date +%s)
echo "check exit $c wall $((t1-t0)) s budget $B" | tee "$O/check.time"
t0=$(date +%s); python -m dyetb keep tests/test_new_clamp.py --budget "$B" --json "$O/keep.json" > "$O/keep.txt" 2>&1; c=$?; t1=$(date +%s)
echo "keep exit $c wall $((t1-t0)) s budget $B" | tee "$O/keep.time"
