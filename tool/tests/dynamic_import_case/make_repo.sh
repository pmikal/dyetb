#!/bin/sh
# Imports by name (dynamic_import case). pkg/__init__.py imports alpha and beta from a list of names; a test
# reaches pkg.alpha only through it. ext/loader.py imports a module by a name it is given (unresolved);
# tests/test_loader.py loads lib.gamma through it and checks the value, tests/test_gamma.py runs gamma without
# checking it (ext and lib are outside pkg, so pkg's list does not bring their tests in). The second commit changes alpha.f and gamma.g. Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/pkg" "$D/ext" "$D/lib" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
cat > pkg/__init__.py <<'P'
import importlib

_MODULES = ["alpha", "beta"]

for _m in _MODULES:
    importlib.import_module(f".{_m}", __name__)
P
cat > pkg/alpha.py <<'P'
def f(x):
    return x + 1
P
cat > pkg/beta.py <<'P'
def b():
    return "b"
P
printf '' > ext/__init__.py; printf '' > lib/__init__.py
cat > lib/gamma.py <<'P'
def g():
    return 1 + 2
P
cat > ext/loader.py <<'P'
import importlib


def load(name):
    return importlib.import_module(name)
P
cat > tests/test_registry.py <<'P'
import sys

import pkg  # noqa: F401  (registers alpha and beta)


def test_alpha_registered():
    assert sys.modules["pkg.alpha"].f(1) == 2
P
cat > tests/test_loader.py <<'P'
from ext.loader import load


def test_load_gamma():
    assert load("lib.gamma").g() == 3
P
cat > tests/test_gamma.py <<'P'
from lib.gamma import g


def test_gamma_runs():
    try:
        g()
    except Exception:
        pass
P
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
git add -A; git commit -qm base
cat > pkg/alpha.py <<'P'
def f(x):
    y = x + 1
    return y
P
cat > lib/gamma.py <<'P'
def g():
    v = 1 + 2
    return v
P
git commit -qam change
