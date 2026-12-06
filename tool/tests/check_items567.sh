#!/bin/sh
# D-074 items 5-7 (defects 18-20). Runs inside dyetb-tool:1. Usage: check_items567.sh OUTDIR
O="$1"; mkdir -p "$O"; fail=0
ok() { if [ "$1" = 0 ]; then echo "ok    $2"; else echo "FAIL  $2"; fail=1; fi; }
# item 5: a failure keeps its logs and says where; the kept log holds the cause
cp -r /h/crash_case /tmp/cc && cd /tmp/cc && git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm c
python -m dyetb audit --budget 3m --quiet > "$O/crash-audit.txt" 2>&1; c=$?
[ $c = 2 ] && ! grep -q Traceback "$O/crash-audit.txt"; ok $? "item 5: audit crash: exit 2, plain message, no traceback"
L=$(sed -n 's/.*kept in \(\/tmp\/dyetb-[a-z0-9_]*\).*/\1/p' "$O/crash-audit.txt" | head -1)
[ -n "$L" ] && grep -q "ERROR collecting tests/test_broken.py" "$L/logs/parta-allowed.log" "$L"/parta/allowed/run1/pytest.log 2>/dev/null; ok $? "item 5: kept log names the collection error"
# item 7: the display cap and marks say how many they hid
cp -r /h/cap_case /tmp/kc && cd /tmp/kc
python -m dyetb check --all --no-cache --quiet --json "$O/cap1.json" > "$O/cap1.txt" 2>&1
grep -q "1 more finding not shown" "$O/cap1.txt"; ok $? "item 7: cap says 1 more finding not shown"
ID=$(python -c "import json;print(json.load(open('$O/cap1.json'))['findings'][0]['id'])")
python -m dyetb mark "$ID" not-useful --reason "cap case" > /dev/null
python -m dyetb check --all --no-cache --quiet --json "$O/cap2.json" > "$O/cap2.txt" 2>&1
grep -q "1 finding is not shown because it was marked not useful" "$O/cap2.txt"; ok $? "item 7: a marked finding is counted as hidden"
# item 6: a line the budget left untried is listed apart from lines no test runs. D-075: on the cut case
# (a break that hangs); the budget case's 64 s run relied on defect 21's cascade, which the set-aside cap ends
sh /h/cut_case/make_repo.sh /tmp/cut6 >/dev/null && cd /tmp/cut6
python -m dyetb check --no-cache --quiet --budget 45s > "$O/cut45.txt" 2>&1; c=$?
[ $c = 3 ] && grep -A1 "not tried, because the budget ran out first" "$O/cut45.txt" | grep -q "pkg/q.py: line 3"; ok $? "item 6: budget-cut line listed apart (exit 3)"
[ $fail = 0 ] && echo "ITEMS 5-7: PASS" || echo "ITEMS 5-7: FAIL"
