#!/bin/sh
# Cache survival: a map entry is invalidated only by a file its test file ran or imports. Adding an
# unrelated module to the shared package, or a helper to the shared tests folder, keeps every entry;
# a new module that one module imports invalidates only the test file that imports that module.
# Runs inside dyetb-tool:1. Usage: check_survival_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/survival_case/make_repo.sh /tmp/sv >/dev/null && cd /tmp/sv
W="python -m dyetb warm --cache-dir /tmp/sv-cache --budget 5m --quiet"
$W --json "$O/w0.json" > /dev/null 2>&1
# 1. an unrelated module in the shared package
printf 'def unused():\n    return 1\n' > app/delta.py; git add -A; git commit -qm "add app/delta.py"
$W --json "$O/w1.json" > /dev/null 2>&1
# 2. a helper in the shared tests folder that no test imports
printf 'HELPER = 1\n' > tests/helpers.py; git add -A; git commit -qm "add tests/helpers.py"
$W --json "$O/w2.json" > /dev/null 2>&1
# 3. a new module, imported by app/beta.py only
printf 'FACTOR = 2\n' > app/epsilon.py
sed -i '1i from app.epsilon import FACTOR  # noqa: F401' app/beta.py; git add -A; git commit -qm "beta imports epsilon"
$W --json "$O/w3.json" > /dev/null 2>&1
# 4. cold check of step 3 against the cached one: the same verdicts
python -m dyetb check --base HEAD~1 --quiet --cache-dir /tmp/sv-cache --json "$O/c3-warm.json" > /dev/null 2>&1
python -m dyetb check --base HEAD~1 --quiet --no-cache --json "$O/c3-cold.json" > /dev/null 2>&1
python /h/check_survival_case.py "$O"
