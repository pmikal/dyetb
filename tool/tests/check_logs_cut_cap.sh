#!/bin/sh
# Kept logs, the budget cut and the display cap. Runs inside dyetb-tool:1. Usage: check_logs_cut_cap.sh OUTDIR
O="$1"; mkdir -p "$O"; fail=0
ok() { if [ "$1" = 0 ]; then echo "ok    $2"; else echo "FAIL  $2"; fail=1; fi; }
# Kept logs: a failure keeps its logs and says where; the kept log holds the cause
cp -r /h/crash_case /tmp/cc && cd /tmp/cc && git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm c
python -m dyetb audit --budget 3m --quiet > "$O/crash-audit.txt" 2>&1; c=$?
[ $c = 2 ] && ! grep -q Traceback "$O/crash-audit.txt"; ok $? "kept logs: audit crash: exit 2, plain message, no traceback"
L=$(sed -n 's/.*kept in \(\/tmp\/dyetb-[a-z0-9_]*\).*/\1/p' "$O/crash-audit.txt" | head -1)
[ -n "$L" ] && grep -q "ERROR collecting tests/test_broken.py" "$L/logs/isolation-allowed.log" "$L"/isolation/allowed/run1/pytest.log 2>/dev/null; ok $? "kept logs: kept log names the collection error"
# Display cap: the display cap and marks say how many they hid
cp -r /h/cap_case /tmp/kc && cd /tmp/kc
python -m dyetb check --all --no-cache --quiet --json "$O/cap1.json" > "$O/cap1.txt" 2>&1
grep -q "1 more finding not shown" "$O/cap1.txt"; ok $? "display cap: cap says 1 more finding not shown"
ID=$(python -c "import json;print(json.load(open('$O/cap1.json'))['findings'][0]['id'])")
python -m dyetb mark "$ID" not-useful --reason "cap case" > /dev/null
python -m dyetb check --all --no-cache --quiet --json "$O/cap2.json" > "$O/cap2.txt" 2>&1
grep -q "1 finding is not shown because it was marked not useful" "$O/cap2.txt"; ok $? "display cap: a marked finding is counted as hidden"
# Budget cut: a line the budget left untried is listed apart from lines no test runs. Uses the cut case
# (a break that hangs), not the budget case: its run only ran out of budget because order-dependent
# tests failed one after another, and the set-aside cap now stops that
sh /h/cut_case/make_repo.sh /tmp/cut6 >/dev/null && cd /tmp/cut6
python -m dyetb check --no-cache --quiet --budget 45s > "$O/cut45.txt" 2>&1; c=$?
[ $c = 3 ] && grep -A1 "not tried, because the budget ran out first" "$O/cut45.txt" | grep -q "pkg/q.py: line 3"; ok $? "budget cut: budget-cut line listed apart (exit 3)"
[ $fail = 0 ] && echo "CRASH, CUT AND CAP CASES: PASS" || echo "CRASH, CUT AND CAP CASES: FAIL"
