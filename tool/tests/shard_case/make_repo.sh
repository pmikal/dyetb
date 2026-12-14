#!/bin/sh
# Sharded warm-up: ten test files of uneven size (file K holds K tests of 0.1 s), 55 tests in all.
# Usage: make_repo.sh DIR
set -e
D=$1; mkdir -p "$D/sc" "$D/tests"; cd "$D"
: > sc/__init__.py
cat > sc/calc.py <<'P'
def add(a, b):
    return a + b


def clamp(x, lo, hi):
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x
P
cat > pyproject.toml <<'P'
[tool.pytest.ini_options]
testpaths = ["tests"]
P
for k in 1 2 3 4 5 6 7 8 9 10; do
  {
    echo "import time"; echo; echo "from sc.calc import add, clamp"
    i=1
    while [ $i -le $k ]; do
      printf '\n\ndef test_f%d_%d():\n    time.sleep(0.1)\n    assert add(%d, %d) == %d\n    assert clamp(%d, 0, 5) == min(%d, 5)\n' $k $i $k $i $((k + i)) $i $i
      i=$((i + 1))
    done
  } > tests/test_f$k.py
done
git init -q . && git add -A && git -c user.name=t -c user.email=t@example.invalid commit -qm "start"
