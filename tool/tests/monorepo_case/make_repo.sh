#!/bin/sh
# Builds the monorepo case as a git repo in $1 (subproject pytest configs, and shared code credited
# to every test it serves). Two subprojects, svc_a and svc_b, each with its own pyproject.toml and pytest settings;
# none at the root. Base commit: the *.base.py versions; the change (working tree vs HEAD, or
# HEAD~1 after the second commit) touches svc_a/billing/{rates,models,registry}.py.
# svc_c and svc_d have a pyproject.toml with no pytest section (pytest finds no configuration in them),
# each has tests/test_api.py, no __init__.py in tests/, and svc_d's test_api.py imports its conftest
# directly: collected together from the root, the second test_api.py fails ("import file mismatch").
# check_collection_case.sh changes svc_d/orders/totals.py on top of this.
set -e
D="$1"; H="$(cd "$(dirname "$0")" && pwd)/src"
rm -rf "$D"; mkdir -p "$D"; cp -r "$H/." "$D/"; cd "$D"
for f in svc_a/billing/rates svc_a/billing/models svc_a/billing/registry; do
  mv "$f.py" "$f.changed"; mv "$f.base.py" "$f.py"
done
git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
for f in svc_a/billing/rates svc_a/billing/models svc_a/billing/registry; do mv "$f.changed" "$f.py"; done
git add -A && git -c user.email=t@t -c user.name=t commit -qm change
