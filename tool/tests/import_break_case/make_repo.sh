#!/bin/sh
# A module that one test file uses while it is imported (import-break case). Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/shop" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
printf '' > shop/__init__.py
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
printf 'def test_nothing():\n    assert True\n' > tests/test_other.py
git add -A; git commit -qm base
cat > shop/cart.py <<'PY'
def label(n):
    n = n + 1
    return n


def idle(n):
    n = n * 3
    return n
PY
# needs label() to be right before it can be imported
cat > tests/test_imported.py <<'PY'
from shop import cart

if cart.label(1) != 2:
    raise ValueError("label is wrong")


def test_label_runs():
    cart.label(5)
PY
# runs both and checks nothing: idle's break must stay a finding
cat > tests/test_weak.py <<'PY'
from shop import cart


def test_idle_runs():
    cart.idle(5)


def test_label_runs_too():
    cart.label(5)
PY
git add -A; git commit -qm "add cart"
