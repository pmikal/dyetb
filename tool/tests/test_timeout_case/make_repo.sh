#!/bin/sh
# A repo with tests that never end: tests/test_hang.py has one that sleeps forever (stopped by the alarm)
# and one that catches every interrupt and sleeps again (stopped by the hard timeout), each followed by a
# test that passes; tests/test_calc.py is ordinary. Usage: make_repo.sh DIR
D=$1; mkdir -p "$D/app" "$D/tests" && cd "$D" || exit 1
printf '' > app/__init__.py
cat > app/calc.py <<'P'
def add(a, b):
    return a + b


def double(x):
    return x * 2
P
cat > tests/test_calc.py <<'P'
from app.calc import add, double


def test_add():
    assert add(2, 3) == 5


def test_double():
    assert double(4) == 8
P
cat > tests/test_hang.py <<'P'
import time

from app.calc import add, double


def test_sleeps_forever():
    assert add(1, 1) == 2
    while True:
        time.sleep(3600)


def test_after_soft():
    assert double(5) == 10


def test_ignores_interrupts():
    assert add(2, 2) == 4
    while True:
        try:
            time.sleep(3600)
        except BaseException:
            pass


def test_after_hard():
    assert add(3, 4) == 7
P
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
git init -q && git add -A && git -c user.name=t -c user.email=t@x commit -qm base
