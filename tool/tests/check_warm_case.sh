#!/bin/sh
# D-076: `dyetb warm` on main, then a new commit that changes one line of core.py, checked with that cache
# and with no cache. Verdicts must be the same, and the warm cache must supply screening.
# Runs inside the dyetb-tool image: check_warm_case.sh OUT (the fixture mounted at /fixture).
set -u
O=$1; mkdir -p "$O"
sh /h/fixture_repo.sh /tmp/wx >/dev/null
cd /tmp/wx
python -m dyetb warm --quiet --json "$O/warm.json" > "$O/warm.txt"; echo "warm exit $?" >> "$O/warm.txt"
sed -i 's/return a + b/return b + a  # order changed/' fixture_app/core.py
git commit -qam "change one line of core.py"
python -m dyetb check --quiet --base HEAD~1 --json "$O/warmcheck.json" > "$O/warmcheck.txt"
python -m dyetb check --quiet --no-cache --base HEAD~1 --json "$O/cold.json" > "$O/cold.txt"
python /h/check_warm_case.py "$O/warm.json" "$O/warmcheck.json" "$O/cold.json"
