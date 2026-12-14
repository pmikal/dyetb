#!/bin/sh
# A small repo whose warm-up takes about 20 s: eight test files, each with one slow test (1.2 s).
# Usage: make_repo.sh DIR
set -e
D=$1; mkdir -p "$D/wp" "$D/tests"; cd "$D"
cat > wp/__init__.py <<'P'
P
cat > wp/calc.py <<'P'
def add(a, b):
    return a + b


def scale(x, k):
    if k == 0:
        return 0
    return x * k
P
cat > pyproject.toml <<'P'
[tool.pytest.ini_options]
testpaths = ["tests"]
P
for i in 1 2 3 4 5 6 7 8; do
cat > tests/test_part$i.py <<P
import time

from wp.calc import add, scale


def test_part$i():
    time.sleep(1.2)
    assert add($i, 1) == $i + 1
    assert scale($i, 2) == 2 * $i
P
done
git init -q . && git add -A && git -c user.name=t -c user.email=t@example.invalid commit -qm "start"
