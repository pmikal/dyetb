#!/bin/sh
# Reuse reporting: every map entry a run looks up and does not reuse is counted, with its reason and the files
# that caused it (the test file itself where no other file did), in the text and the JSON. Never mapped, a new
# test file, an entry stored by an older dyetb (no name record) whose key changed (git names conftest.py), a
# name record whose entry is gone, an entry stored only with another environment, and a check.
# Runs inside dyetb-tool:1. Usage: check_reuse_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/survival_case/make_repo.sh /tmp/ru >/dev/null && cd /tmp/ru
W="python -m dyetb warm --cache-dir /tmp/ru-cache --budget 5m --quiet"
XC=$(ls -d /tmp/ru-cache/xc/* 2>/dev/null)
$W --json "$O/w0.json" > "$O/w0.txt" 2>&1
XC=$(ls -d /tmp/ru-cache/xc/*)
# 1. a new test file
printf 'from app.alpha import name_alpha\n\n\ndef test_new():\n    assert name_alpha() == "alpha"\n' > tests/test_new.py
git add -A; git commit -qm new
$W --json "$O/w1.json" > "$O/w1.txt" 2>&1
# 2. an entry stored by an older dyetb (no name record), then conftest.py added: every key changes
rm -rf "$XC/mapname"
printf 'import pytest\n' > conftest.py; git add -A; git commit -qm conftest
$W --json "$O/w2.json" > "$O/w2.txt" 2>&1
# 3. the entry a name record points to is gone (a cache restored in part)
python - "$XC" <<'P'
import json, os, sys
sys.path.insert(0, "/opt/dyetb-tool")
from dyetb.xcache import XCache
xc = XCache("/tmp/ru-cache", "/tmp/ru")
os.remove(xc._path("map", xc.file_key("tests/test_beta.py")))
P
$W --json "$O/w3.json" > "$O/w3.txt" 2>&1
# 4. entries stored only with another Python or other packages
mv "$XC" "$(dirname "$XC")/0000-other-environment"
$W --json "$O/w4.json" > "$O/w4.txt" 2>&1
# 5. a check: a changed module, in the text and the JSON
sed -i 's/return x + x/return x + x  # gamma/' app/gamma.py; git commit -qam gamma
python -m dyetb check --base HEAD~1 --quiet --cache-dir /tmp/ru-cache --json "$O/c5.json" > "$O/c5.txt" 2>&1
# 6. the test file (its key) and a module it depends on change in one commit: only the key's file is named
$W --json "$O/w5.json" > "$O/w5.txt" 2>&1
printf '\n\ndef test_more():\n    assert name_alpha() == "alpha"\n' >> tests/test_alpha.py
sed -i 's/return x + x/return x + x  # alpha/' app/alpha.py; git commit -qam alpha
$W --json "$O/w6.json" > "$O/w6.txt" 2>&1
python /h/check_reuse_case.py "$O"
