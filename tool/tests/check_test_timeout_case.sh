#!/bin/sh
# Per-test timeout: tests that never end are stopped in the map and screening runs, set aside as
# "timed out" and listed; the phases finish and the other tests (also those after them in the same file)
# are mapped and screened. Runs inside dyetb-tool:1. Usage: check_test_timeout_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/test_timeout_case/make_repo.sh /tmp/tt >/dev/null && cd /tmp/tt
s=$(date +%s); python -m dyetb warm --test-timeout 3 --budget 10m --cache-dir /tmp/tt-cache --quiet --json "$O/warm.json" > "$O/warm.txt" 2>&1
echo $(( $(date +%s) - s )) > "$O/warm.wall"
s=$(date +%s); python -m dyetb check --all --test-timeout 3 --budget 10m --no-cache --quiet --json "$O/check.json" > "$O/check.txt" 2>&1
echo $(( $(date +%s) - s )) > "$O/check.wall"
printf '[tool.dyetb]\ntest_timeout = "soon"\n' >> pyproject.toml
python -m dyetb check --all --no-cache --quiet > "$O/bad.txt" 2>&1; echo $? > "$O/bad.exit"
python /h/check_test_timeout_case.py "$O"
