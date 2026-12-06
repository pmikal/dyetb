#!/bin/sh
# Builds the widening case as a git repo in $1. Base: core.py before the change; the change
# touches core.py only. Expected (expected.json): the direct test of core.scale is weak, so the
# narrow set leaves a survivor that the wider set (test_doubled, via toy.util) catches; the line
# reached only through importlib (test_dyn) is "no test runs it" in the narrow set and reached in
# the wider one (a test file with no project import is always in the wider set).
set -e
D="$1"; H="$(cd "$(dirname "$0")" && pwd)/src"
rm -rf "$D"; mkdir -p "$D"; cp -r "$H/." "$D/"; cd "$D"
mv toy/core.py /tmp/core.changed.py.$$ && mv toy/core.base.py toy/core.py
git init -q . && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
mv /tmp/core.changed.py.$$ toy/core.py
