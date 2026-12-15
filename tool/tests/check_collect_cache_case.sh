#!/bin/sh
# Collection cached per test file: a new commit collects only the new and changed test files, the
# repo's own configuration still decides what is collected, and the result equals a full collection.
# Runs inside dyetb-tool:1. Usage: check_collect_cache_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/survival_case/make_repo.sh /tmp/cc >/dev/null && cd /tmp/cc
mkdir -p candidates; printf 'def test_outside():\n    assert True\n' > candidates/test_outside.py
git add -A; git commit -qm "a test file outside testpaths"
C="python -m dyetb check --all --quiet --budget 5m --cache-dir /tmp/cc-cache"
$C --json "$O/r0.json" > /dev/null 2>&1
# 1: one test file changes, one is new
printf '\n\ndef test_more():\n    assert name_alpha() == "alpha"\n' >> tests/test_alpha.py
printf 'from app.beta import name_beta\n\n\ndef test_new():\n    assert name_beta() == "beta"\n' > tests/test_new.py
git add -A; git commit -qm "change and add test files"
$C --json "$O/r1.json" > /dev/null 2>&1
python -m dyetb check --all --quiet --budget 5m --no-cache --json "$O/r1-full.json" > /dev/null 2>&1
# 1b: only the file outside testpaths changes
printf '\n\ndef test_outside_2():\n    assert True\n' >> candidates/test_outside.py; git commit -qam "outside"
$C --json "$O/r1b.json" > /dev/null 2>&1
# 2: a test file that no longer collects
printf 'import app.missing_module\n' >> tests/test_gamma.py; git commit -qam "gamma breaks"
$C --json "$O/r2.json" > "$O/r2.txt" 2>&1
python /h/check_collect_cache_case.py "$O"
