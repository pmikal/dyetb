#!/bin/sh
# Subprocess helper case: a test that starts the child process through a helper method is the only test that
# notices a break on the flag line; the coverage map does not see child processes, so the break must
# still be judged by that test (the subprocess screening). Runs inside dyetb-tool:1 with the tool on PYTHONPATH.
# Usage: check_subproc_helper_case.sh OUTDIR
O="$1"; mkdir -p "$O"
cp -r /h/subproc_helper_case /tmp/sph && cd /tmp/sph
python -m dyetb check --all --no-cache --quiet --json "$O/check.json" > "$O/report.txt"; echo "check exit $?" > "$O/exits.txt"
python /h/check_subproc_helper_case.py "$O/check.json" /h/subproc_helper_case/expected.json
