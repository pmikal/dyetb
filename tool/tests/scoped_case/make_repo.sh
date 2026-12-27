#!/bin/sh
# A change with its own test file, next to older tests (scoped case). Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/shop" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
printf '' > shop/__init__.py
printf '.dyetb/\n' > .gitignore
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
cat > shop/cart.py <<'PY'
def price(n, each):
    total = n * each
    return total
PY
# the older tests: they leave a mark, so the case can tell that --tests does not run them
cat > tests/test_old.py <<'PY'
import os

from shop.cart import price


def test_price():
    open(os.environ.get("OLD_RAN", os.devnull), "a").write("x")
    assert price(2, 3) == 6
PY
git add -A; git commit -qm base
cat > shop/cart.py <<'PY'
TABLE = {}


def price(n, each):
    total = each * n
    return total


def discount(total):
    if total > 10:
        total = total - 5
    return total


def rate(code):
    if code not in TABLE:
        TABLE[code] = len(code) * 2
    return TABLE[code]


def unused(n):
    n = n + 1
    return n
PY
# price is only run; discount is checked; rate is filled by the first test and checked by the second
cat > tests/test_new.py <<'PY'
from shop.cart import discount, price, rate


def test_total():
    price(2, 3)


def test_discount():
    assert discount(20) == 15
    assert discount(10) == 10


def test_rate_runs():
    rate("abc")


def test_rate_value():
    assert rate("abc") == 6


def test_wrong():
    assert discount(1) == 2
PY
