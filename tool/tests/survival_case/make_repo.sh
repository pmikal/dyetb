#!/bin/sh
# A shared package with three modules and one test file each (survival case). Usage: make_repo.sh DIR
set -e
D="$1"; rm -rf "$D"; mkdir -p "$D/app" "$D/tests"; cd "$D"
git init -q; git config user.email t@example.com; git config user.name t
printf '' > app/__init__.py
for m in alpha beta gamma; do
  cat > app/$m.py <<PY
def double_$m(x):
    if x > 10:
        return x * 2
    return x + x


def name_$m():
    return "$m"
PY
  cat > tests/test_$m.py <<PY
from app.$m import double_$m, name_$m


def test_double():
    assert double_$m(3) == 6
    assert double_$m(20) == 40


def test_name():
    assert name_$m() == "$m"
PY
done
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
git add -A; git commit -qm base
