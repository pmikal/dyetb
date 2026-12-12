#!/bin/sh
# Lazy one-time initialisation: a break in the body that builds module state on the first call must
# not be "no test noticed" when another test calls the same function alone and catches it.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_lazy_case.sh OUTDIR
O="$1"; mkdir -p "$O"
cp -r /h/lazy_case /tmp/lc && cd /tmp/lc
python -m dyetb check --all --no-cache --quiet --json "$O/check.json" > "$O/report.txt"; echo "check exit $?" > "$O/exits.txt"
python /h/check_lazy_case.py "$O/check.json" /h/lazy_case/expected.json
