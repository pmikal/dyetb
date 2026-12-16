#!/bin/sh
# Mapping-budget fixture. app/core.py is imported by tests/test_core.py (fast; catches a break in
# double(), lets one in half() go unnoticed) and by tests/test_zslow.py (catches both half() and
# triple(), but takes 70 s while the coverage map runs: DYETB_COV_DATA is set only then). app/other.py
# is imported by tests/test_other.py alone, whose weak test lets a break in inc() go unnoticed.
# Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/app" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
printf '' > app/__init__.py
cat > app/core.py <<'PY'
def double(x):
    return x * 2


def half(x):
    return x // 2


def triple(x):
    return x * 3
PY
cat > app/other.py <<'PY'
def inc(x):
    return x + 1
PY
cat > tests/test_core.py <<'PY'
from app.core import double, half


def test_double():
    assert double(3) == 6


def test_half_runs():
    assert half(8) is not None
PY
cat > tests/test_other.py <<'PY'
from app.other import inc


def test_inc_runs():
    assert inc(1) is not None
PY
cat > tests/test_zslow.py <<'PY'
import os
import time

from app.core import half, triple


def test_half_and_triple():
    if os.environ.get("DYETB_COV_DATA"):
        time.sleep(70)
    assert half(8) == 4
    assert triple(2) == 6
PY
cat > pyproject.toml <<'PY'
[tool.pytest.ini_options]
testpaths = ["tests"]
PY
git add -A; git commit -qm base
