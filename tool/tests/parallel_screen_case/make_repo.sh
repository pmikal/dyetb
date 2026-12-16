#!/bin/sh
# Parallel screening fixture: slow tests (each screening run about 24 s), a test that writes a file in
# the repo and fails if it is there already (copies must not meet), and a test that fails once in its
# third run anywhere (flaky; a run counter outside the repo). Usage: make_repo.sh DIR COUNTER
set -e
D="$1"; C="$2"; rm -rf "$D" "$C"; mkdir -p "$D/app" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
printf '' > app/__init__.py
cat > app/calc.py <<'PY'
def clamp(x, lo, hi):
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x


def scale(x, k):
    return x * k
PY
cat > tests/test_slow.py <<'PY'
import time

from app.calc import clamp, scale


def test_clamp_low():
    time.sleep(4)
    assert clamp(-5, 0, 10) == 0


def test_clamp_high():
    time.sleep(4)
    assert clamp(50, 0, 10) == 10


def test_clamp_mid():
    time.sleep(4)
    assert clamp(5, 0, 10) == 5


def test_scale():
    time.sleep(4)
    assert scale(3, 2) == 6
PY
cat > tests/test_writes.py <<'PY'
import os
import time

from app.calc import scale


def test_writes_in_repo():
    p = os.path.join(os.path.dirname(__file__), "..", "scratch.txt")
    assert not os.path.exists(p)
    with open(p, "w") as fh:
        fh.write("x")
    time.sleep(4)
    os.remove(p)
    assert scale(2, 2) == 4
PY
cat > tests/test_flaky.py <<PY
from app.calc import scale


def test_third_run_fails():
    with open("$C", "a") as fh:
        fh.write("x")
    with open("$C") as fh:
        n = len(fh.read())
    assert scale(1, 1) == 1 and n != 3
PY
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
git add -A; git commit -qm base
