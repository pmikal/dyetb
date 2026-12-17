#!/bin/sh
# The mapping share (--map-share) counts time spent mapping, the narrow and the wider maps together, not
# time since the check started: a slow narrow phase does not use up the wider map's share. When the share
# does stop the wider map, the report says the mapping share stopped it, not the budget.
# Runs inside dyetb-tool:1. Usage: check_map_spent_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/map_spent_case/make_repo.sh /tmp/mspent >/dev/null
cd /tmp/mspent
# 1. 20% of 200 s is 40 s of mapping; the narrow phase runs past 40 s, the maps take about 17 s in all
python -m dyetb check --base HEAD^ --no-cache --jobs 1 --budget 200s --map-share 20 --json "$O/spent.json" > "$O/spent.txt" 2> "$O/spent.err"
# 2. 6% of 200 s is 12 s: after the narrow map (about 6 s) the wider map (about 11 s) does not fit, so the share stops it
python -m dyetb check --base HEAD^ --no-cache --jobs 1 --budget 200s --map-share 6 --json "$O/share.json" > "$O/share.txt" 2> "$O/share.err"
python /h/check_map_spent_case.py "$O"
