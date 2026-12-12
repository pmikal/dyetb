#!/bin/sh
# Collect crash case: a vendored self-test script ends the process at import, so pytest dies during the
# collect-only run (INTERNALERROR, exit 3). dyetb check must stop with exit 2, "could not run", and say why.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_collect_crash_case.sh OUTDIR
O="$1"; mkdir -p "$O"
cp -r /h/collect_crash_case /tmp/ccc && cd /tmp/ccc
python -m dyetb check --all --no-cache --quiet --json "$O/check.json" > "$O/report.txt" 2> "$O/stderr.txt"; echo "check exit $?" > "$O/exits.txt"
python /h/check_collect_crash_case.py "$O" /h/collect_crash_case/expected.json
