#!/bin/sh
# Parallel mapping: twelve test files, each with two tests that sleep 0.6 s. Every test writes a
# file at a fixed place in the repo and reads it back, so two test runs sharing one copy of the
# repo would see each other's writes. One function is checked only for not returning None (a finding).
# Usage: make_repo.sh DIR
set -e
D=$1; mkdir -p "$D/pc" "$D/tests"; cd "$D"
: > pc/__init__.py
cat > pc/calc.py <<'P'
def add(a, b):
    return a + b


def scale(x, k):
    if k == 0:
        return 0
    return x * k


def ratio(a, b):
    if b == 0:
        return None
    return a / b
P
cat > pyproject.toml <<'P'
[tool.pytest.ini_options]
testpaths = ["tests"]
P
cat > tests/conftest.py <<'P'
import os
import time

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def scratch(request):
    """A file at a fixed place in the repo: written, then read back after a pause."""
    p = os.path.join(HERE, "scratch.txt")
    with open(p, "w") as fh:
        fh.write(request.node.nodeid)
    time.sleep(0.6)
    with open(p) as fh:
        assert fh.read() == request.node.nodeid, "another test run wrote the same file"
    return p
P
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
cat > tests/test_part$i.py <<P
from pc.calc import add, ratio, scale


def test_add_$i(scratch):
    assert add($i, 1) == $i + 1
    assert scale($i, 2) == 2 * $i


def test_ratio_$i(scratch):
    assert ratio($i, 2) is not None
P
done
git init -q . && git add -A && git -c user.name=t -c user.email=t@example.invalid commit -qm "start"
