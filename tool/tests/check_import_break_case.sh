#!/bin/sh
# A break that keeps a test file from being imported: pytest stops there and runs no test. It is a
# detection, not "survived". A break the tests run and do not check stays a finding.
# Runs inside dyetb-tool:1. Usage: check_import_break_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/import_break_case/make_repo.sh /tmp/ib >/dev/null && cd /tmp/ib
for j in 1 2; do
  python -m dyetb check --base HEAD~1 --quiet --no-cache --jobs $j --json "$O/jobs$j.json" > "$O/jobs$j.txt" 2>&1
done
python /h/check_import_break_case.py "$O"
