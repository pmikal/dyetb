#!/bin/sh
# Test files collected each under their own pytest root, and never dropped silently.
# The monorepo case's svc_c and svc_d have a pyproject.toml with no pytest section, each has
# tests/test_api.py with no __init__.py, and svc_d/tests/test_api.py (the main tests of
# svc_d/orders/totals.py) imports its conftest directly. With pytest before 8.1, collected together
# from the root, svc_d/tests/test_api.py fails ("import file mismatch").
#   base:     the commit changes totals.discounted (its range check and rounding), checked with the
#             image's pytest and with pytest 7.4 (/opt/pytest7): every test file must be collected;
#   optional: one more test file, the only test of totals.items(), imports a module that is not
#             installed: it must be listed with its reason, and items()'s line must be "not judged",
#             not "run by no test".
# Runs inside dyetb-tool:1. Usage: check_collection_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/monorepo_case/make_repo.sh /tmp/c >/dev/null; cd /tmp/c
G="git -c user.email=t@t -c user.name=t"
cp svc_d/orders/totals.py /tmp/totals.new
cat > svc_d/orders/totals.py <<'PY'
def total(lines):
    return sum(x["price"] * x["qty"] for x in lines)


def discounted(lines, pct):
    t = total(lines)
    return t - t * pct / 100
PY
$G commit -qam "totals: base"; cp /tmp/totals.new svc_d/orders/totals.py; $G commit -qam "totals: range check, rounding"
python -m pytest --version > "$O/pytest-default.txt" 2>&1
PYTHONPATH=/opt/pytest7:/opt/dyetb-tool python -m pytest --version > "$O/pytest7.txt" 2>&1
python -m dyetb check --no-cache --quiet --base HEAD~1 --json "$O/default.json" > "$O/default.txt" 2>&1; echo $? > "$O/default.exit"
PYTHONPATH=/opt/pytest7:/opt/dyetb-tool python -m dyetb check --no-cache --quiet --base HEAD~1 --json "$O/pytest7.json" \
  > "$O/pytest7.txt.report" 2>&1; echo $? > "$O/pytest7.exit"
cat > svc_d/tests/test_optional.py <<'PY'
import not_installed_extra  # noqa: F401  (an optional dependency this environment does not have)
from orders import totals


def test_items():
    assert totals.items([{"price": 1, "qty": 2}, {"price": 3, "qty": 1}]) == 3
PY
$G add -A; $G commit -qm "a test file that needs an optional dependency"
python -m dyetb check --no-cache --quiet --base HEAD~2 --json "$O/optional.json" > "$O/optional.txt" 2>&1; echo $? > "$O/optional.exit"
python /h/check_collection_case.py "$O"
