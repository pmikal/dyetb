#!/bin/sh
# D-074 item 2 (defect 15): a monorepo whose subprojects each have their own pytest configuration.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_monorepo_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/monorepo_case/make_repo.sh /tmp/m >/dev/null; cd /tmp/m
python -m dyetb check --no-cache --quiet --json "$O/root.json" > "$O/root.txt" 2>&1; echo $? > "$O/root.exit"
python -m dyetb check svc_a --no-cache --quiet --json "$O/sub.json" > "$O/sub.txt" 2>&1; echo $? > "$O/sub.exit"
python -m dyetb keep tests/test_registry.py --path svc_a --json "$O/keep.json" > "$O/keep.txt" 2>&1; echo $? > "$O/keep.exit"
python -m dyetb audit --quiet > "$O/audit-root.txt" 2>&1; echo $? > "$O/audit-root.exit"
python /h/check_monorepo_case.py "$O"
