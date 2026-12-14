#!/bin/sh
# Deferred test files: tests/test_heavy.py (six tests of 0.4 s) is the only test file that runs
# clamp(); tests/test_calc.py and tests/test_misc.py are quick. Usage: make_repo.sh DIR
set -e
D=$1; mkdir -p "$D/dc" "$D/tests"; cd "$D"
: > dc/__init__.py
cat > dc/calc.py <<'P'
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
cat > tests/test_calc.py <<'P'
from dc.calc import add


def test_add():
    assert add(2, 3) == 5
P
cat > tests/test_misc.py <<'P'
from dc import calc


def test_has_add():
    assert calc.add(0, 0) == 0
P
{
  echo "import time"; echo; echo "import pytest"; echo; echo "from dc.calc import clamp"; echo; echo
  echo '@pytest.mark.parametrize("x,want", [(-5, 0), (0, 0), (3, 3), (5, 5), (9, 5), (6, 5)])'
  echo 'def test_clamp(x, want):'
  echo '    time.sleep(0.4)'
  echo '    assert clamp(x, 0, 5) == want'
} > tests/test_heavy.py
git init -q . && git add -A && git -c user.name=t -c user.email=t@example.invalid commit -qm "start"
