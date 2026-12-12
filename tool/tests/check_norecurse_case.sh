#!/bin/sh
# Norecurse case: who left a test file out, pytest's default norecursedirs or the repo's configuration.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_norecurse_case.sh OUTDIR
O="$1"; mkdir -p "$O"
for d in default repo_set; do
  rm -rf /tmp/nr-$d && cp -r /h/norecurse_case/$d /tmp/nr-$d && cd /tmp/nr-$d
  python -m dyetb check --all --no-cache --quiet --json "$O/$d.json" > "$O/$d.txt"; echo "$d exit $?" >> "$O/exits.txt"
done
python /h/check_norecurse_case.py "$O" /h/norecurse_case/expected.json
