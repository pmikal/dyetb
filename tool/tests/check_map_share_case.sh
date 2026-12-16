#!/bin/sh
# Mapping budget (--map-share): a check maps for at most its share of the budget (default 40%), then
# judges with the map it has. Lines an unmapped test file may reach are "not judged: map incomplete",
# never findings; lines only mapped test files reach are judged as usual.
# Runs inside dyetb-tool:1. Usage: check_map_share_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/map_share_case/make_repo.sh /tmp/ms >/dev/null
cd /tmp/ms
# 1. default share: 40% of 60 s is 24 s, so test_zslow.py (70 s under the map) is not mapped
python -m dyetb check --all --no-cache --jobs 1 --budget 60s --json "$O/short.json" > "$O/short.txt" 2> "$O/short.err"
# 2. --map-share 100 and enough budget: every test file mapped, the control
python -m dyetb check --all --no-cache --jobs 1 --budget 6m --map-share 100 --json "$O/full.json" > "$O/full.txt" 2> "$O/full.err"
python /h/check_map_share_case.py "$O"
