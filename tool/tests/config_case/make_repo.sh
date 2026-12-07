#!/bin/sh
# A repo that needs dyetb's configuration: svc's tests need a pytest option (--rates FILE, given by
# its Makefile in real life) and must start in svc/ (they open data files by relative path).
# bench/ holds a test outside the configured test roots, and tools/gen.py is a changed script outside
# the configured source paths. Two commits: a base, then the change dyetb checks.
# Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D"; cd "$D"
G="git -c user.email=t@t -c user.name=t"
git init -q .
mkdir -p svc/pricing svc/tests svc/data bench tools
cat > svc/pyproject.toml <<'T'
[project]
name = "svc"
version = "0"
T
touch svc/pricing/__init__.py
cat > svc/conftest.py <<'T'
import json

import pytest


def pytest_addoption(parser):
    parser.addoption("--rates", help="price table (JSON); `make test` passes data/rates.json")


@pytest.fixture
def table(request):
    path = request.config.getoption("rates")
    if not path:
        raise RuntimeError("run with --rates data/rates.json (see the Makefile)")
    with open(path) as fh:
        return json.load(fh)
T
echo '{"apple": 1.0, "pear": 2.5}' > svc/data/rates.json
echo 'Apple' > svc/data/label.txt
cat > svc/tests/test_rates.py <<'T'
from pricing import rates


def test_small_order(table):
    assert rates.price(table, "apple", 2) == 2.0
    assert rates.price(table, "pear", 9) == 22.5


def test_bulk_discount_starts_at_ten(table):
    assert rates.price(table, "apple", 10) == 9.0
    assert rates.price(table, "pear", 3) == 7.5


def test_label():
    with open("data/label.txt") as fh:       # relative to svc/, where `make test` runs pytest
        assert rates.label("apple") == fh.read().strip()
T
cat > bench/test_speed.py <<'T'
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "svc"))
from pricing import rates  # noqa: E402


def test_runs():
    rates.price({"apple": 1.0}, "apple", 1)
T
cat > svc/pricing/rates.py <<'T'
def price(table, item, qty):
    return table[item] * qty


def label(item):
    return item
T
cat > tools/gen.py <<'T'
def main():
    print("generated")
T
cat > Makefile <<'T'
test:
	cd svc && python -m pytest --rates data/rates.json
T
$G add -A; $G commit -qm base
cat > svc/pricing/rates.py <<'T'
def price(table, item, qty):
    unit = table[item]
    if qty >= 10:
        unit = unit * 0.9
    return round(unit * qty, 2)


def label(item):
    return item[0].upper() + item[1:]
T
cat > tools/gen.py <<'T'
def main(n=1):
    for _ in range(n):
        print("generated")
T
$G commit -qam "bulk discount, labels"
