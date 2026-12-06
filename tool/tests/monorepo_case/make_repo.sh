#!/bin/sh
# Builds the monorepo case as a git repo in $1 (public fixture for field-report items 2 and 3,
# D-074). Two subprojects, svc_a and svc_b, each with its own pyproject.toml and pytest settings;
# none at the root. Base commit: the *.base.py versions; the change (working tree vs HEAD, or
# HEAD~1 after the second commit) touches svc_a/billing/{rates,models,registry}.py.
set -e
D="$1"; H="$(cd "$(dirname "$0")" && pwd)/src"
rm -rf "$D"; mkdir -p "$D"; cp -r "$H/." "$D/"; cd "$D"
for f in svc_a/billing/rates svc_a/billing/models svc_a/billing/registry; do
  mv "$f.py" "$f.changed"; mv "$f.base.py" "$f.py"
done
git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
for f in svc_a/billing/rates svc_a/billing/models svc_a/billing/registry; do mv "$f.changed" "$f.py"; done
git add -A && git -c user.email=t@t -c user.name=t commit -qm change
