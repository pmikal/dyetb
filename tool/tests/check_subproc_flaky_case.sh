#!/bin/sh
# Subprocess flaky case: flakypkg's three child-process tests behave flakily in deterministic ways
# (A breaks for good, B catches once, C is plain). Runs inside dyetb-tool:1 with the tool on PYTHONPATH.
# Usage: check_subproc_flaky_case.sh OUTDIR
O="$1"; mkdir -p "$O"
rm -f /tmp/dyetb-subproc-flaky-case-*
rm -rf /tmp/spf && cp -r /h/subproc_flaky_case /tmp/spf && cd /tmp/spf
python -m dyetb check --all --no-cache --quiet --json "$O/check.json" > "$O/report.txt"; echo "check exit $?" > "$O/exits.txt"
python /h/check_subproc_flaky_case.py "$O/check.json" /h/subproc_flaky_case/expected.json
