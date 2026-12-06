#!/bin/sh
# Build the fixture's git history inside a container (never on the fixture itself):
# base commit = fixture without the dyetb check cases; head = with them. Usage: fixture_repo.sh DEST
set -eu
DEST=$1
rm -rf "$DEST"; mkdir -p "$DEST"
cp -r /fixture/. "$DEST"/
find "$DEST" -name __pycache__ -prune -exec rm -rf {} +
cd "$DEST"
git init -q -b main
git config user.email dyetb@example.invalid; git config user.name dyetb
mkdir -p /tmp/held
mv fixture_app/quality.py tests/test_quality.py /tmp/held/
git add -A; git commit -qm "base: fixture without the dyetb check cases"
mv /tmp/held/quality.py fixture_app/; mv /tmp/held/test_quality.py tests/
git add -A; git commit -qm "head: add quality.py and its tests"
