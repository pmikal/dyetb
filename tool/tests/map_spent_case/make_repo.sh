#!/bin/sh
# Mapping time spent, not elapsed. The change is in app/core.py. tests/test_core.py imports it directly
# and takes 5 s in every run, so its map, screening and breaks take most of a minute; it catches every
# break except one in half(), and never runs triple(). tests/test_wide.py imports app/core.py only through
# app/api.py, so only the wider check maps it; it takes 10 s a run and catches breaks in half() and triple().
# Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/app" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
printf '' > app/__init__.py
printf 'def double(x):\n    return x\n' > app/core.py
cat > app/api.py <<'PY'
from app import core


def halve(x):
    return core.half(x)


def thrice(x):
    return core.triple(x)
PY
cat > tests/test_core.py <<'PY'
import time

from app import core


def test_core():
    time.sleep(5)
    assert core.double(3) == 6
    assert core.quad(2) == 8
    assert core.neg(2) == -2
    assert core.square(3) == 9
    assert core.inc(1) == 2
    assert core.half(8) is not None
PY
cat > tests/test_wide.py <<'PY'
import time

from app import api


def test_wide():
    time.sleep(10)
    assert api.halve(8) == 4
    assert api.thrice(2) == 6
PY
cat > pyproject.toml <<'PY'
[tool.pytest.ini_options]
testpaths = ["tests"]
PY
git add -A; git commit -qm base
cat > app/core.py <<'PY'
def double(x):
    return x * 2


def quad(x):
    return x * 4


def neg(x):
    return -x


def square(x):
    return x * x


def inc(x):
    return x + 1


def half(x):
    return x // 2


def triple(x):
    return x * 3
PY
git commit -qam change
