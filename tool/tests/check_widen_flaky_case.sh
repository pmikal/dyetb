#!/bin/sh
# Widen flaky case: a survivor of the narrow set whose only catching test, found by widening, catches once.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_widen_flaky_case.sh OUTDIR
O="$1"; mkdir -p "$O"
rm -f /tmp/dyetb-widen-flaky-case
sh /h/widen_flaky_case/make_repo.sh /tmp/wfc && cd /tmp/wfc
python -m dyetb check --base HEAD --no-cache --quiet --json "$O/check.json" > "$O/report.txt"; echo "check exit $?" > "$O/exits.txt"
python /h/check_widen_flaky_case.py "$O/check.json" /h/widen_flaky_case/expected.json
