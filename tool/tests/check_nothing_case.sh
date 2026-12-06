#!/bin/sh
# D-074 item 1 (defect 14): with no break tried, check, keep and audit never print a pass and never exit 0.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_nothing_case.sh OUTDIR
O="$1"; mkdir -p "$O"; fail=0
cp -r /h/nothing_case /tmp/nc && cd /tmp/nc
python -m dyetb check --all --no-cache --quiet > "$O/check-all.txt"; c1=$?
python -m dyetb keep tests/test_mod.py --budget 2m > "$O/keep.txt"; c2=$?
python -m dyetb audit --budget 2m --quiet > "$O/audit.txt"; c3=$?
cp -r /h/monorepo_case /tmp/mc_src 2>/dev/null; sh /h/monorepo_case/make_repo.sh /tmp/mc >/dev/null
(cd /tmp/mc/svc_a && python -m dyetb keep tests/test_registry.py --budget 1s > "$O/keep-budget.txt"); c4=$?
for x in "check-all $c1" "keep $c2" "audit $c3" "keep-budget $c4"; do
  set -- $x
  if [ "$2" = 0 ] || grep -q "Every break tried was noticed\|catches nothing" "$O/$1.txt"; then
    echo "FAIL $1 (exit $2)"; fail=1
  else echo "ok   $1 (exit $2)"; fi
done
[ $fail = 0 ] && echo "NOTHING CASE: PASS" || echo "NOTHING CASE: FAIL"
