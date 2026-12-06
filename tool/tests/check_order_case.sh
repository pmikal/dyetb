#!/bin/sh
# D-075 item 2 (defect 21): order-dependent tests are never behind a "no test noticed"; the set-aside cap.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_order_case.sh OUTDIR
O="$1"; mkdir -p "$O"
cp -r /h/order_case /tmp/oc && cd /tmp/oc
python -m dyetb check --all --no-cache --quiet --json "$O/check.json" > "$O/report.txt"; echo "check exit $?" > "$O/exits.txt"
cp tests/test_new_scale.py.txt tests/test_new_scale.py
python -m dyetb keep tests/test_new_scale.py --budget 5m --json "$O/keep.json" > "$O/keep.txt"; echo "keep exit $?" >> "$O/exits.txt"
rm tests/test_new_scale.py
python -m dyetb audit --budget 5m --quiet --json "$O/audit.json" > "$O/audit.txt"; echo "audit exit $?" >> "$O/exits.txt"
python /h/check_order_case.py "$O/check.json" "$O/keep.json" /h/order_case/expected.json
