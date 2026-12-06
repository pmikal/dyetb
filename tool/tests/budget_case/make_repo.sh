#!/bin/sh
# Builds the budget case as a git repo in $1 (D-074 item 4; defects 8, 10, 17). Base commit: calc.py
# with scale() returning x * k; the change adds a guard and a local variable. test_order.py's tests depend on
# test order (each fails alone); test_slow.py makes a whole-suite run take about 20 s. The new test
# for `dyetb keep` is written as tests/test_new_clamp.py after the commits.
set -e
D="$1"; H="$(cd "$(dirname "$0")" && pwd)/src"
rm -rf "$D"; mkdir -p "$D"; cp -r "$H/." "$D/"; cd "$D"
mv tests/test_new_clamp.py.txt /tmp/new_clamp.$$
cp pkg/calc.py /tmp/calc.changed.$$
python3 - <<'PY'
s = open("pkg/calc.py").read()
s = s.replace('    if k < 0:\n        raise ValueError("negative factor")\n    result = x * k\n    return result\n', '    return x * k\n')
open("pkg/calc.py", "w").write(s)
PY
git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
mv /tmp/calc.changed.$$ pkg/calc.py
git add -A && git -c user.email=t@t -c user.name=t commit -qm change
mv /tmp/new_clamp.$$ tests/test_new_clamp.py
