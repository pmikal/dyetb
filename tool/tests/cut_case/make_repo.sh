#!/bin/sh
# Builds the cut case as a git repo in $1 (the budget cut, with no order-dependent tests). The change makes
# `items.pop()` the loop's only step: removing it makes drain() loop for ever, so the break's pytest run
# hangs until it is cut. The test sleeps 4 s, so the break's own timeout (10 x clean time) is about 50 s,
# longer than the budget left after setup: the budget, not the timeout, ends the run, and the line is
# "not tried", never a verdict.
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/pkg" "$D/tests"; cd "$D"
printf '[project]\nname = "cut-case"\nversion = "0.0.0"\n' > pyproject.toml
: > pkg/__init__.py
cat > tests/test_q.py <<'PY'
import time

from pkg.q import drain


def test_drain():
    time.sleep(4.0)
    assert drain([1, 2, 3]) == 0
PY
printf 'def drain(items):\n    while items:\n        del items[-1]\n    return len(items)\n' > pkg/q.py
git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
printf 'def drain(items):\n    while items:\n        items.pop()\n    return len(items)\n' > pkg/q.py
git add -A && git -c user.email=t@t -c user.name=t commit -qm change
