#!/bin/sh
# dyetb check --tests: only the named test files are run against the changed lines; survivors are labelled for
# these tests only; an index adds which other tests run the function; the tasks work with dyetb verify.
# Runs inside dyetb-tool:1. Usage: check_scoped_case.sh OUTDIR
O="$1"; mkdir -p "$O"
D="python -m dyetb"
sh /h/scoped_case/make_repo.sh /tmp/sc >/dev/null && cd /tmp/sc
export OLD_RAN=/tmp/old-ran
$D check --base HEAD --quiet --tests tests/test_new.py --json "$O/plain.json" > "$O/plain.txt" 2>&1; echo $? > "$O/plain.exit"
ls -A .dyetb > "$O/left.txt" 2>/dev/null
cat /tmp/old-ran > "$O/old-ran.txt" 2>/dev/null
# the index is recorded on the base commit, as CI does
git stash -qu; $D record -- python -m pytest -q > "$O/record.txt" 2>&1; $D merge .dyetb/records >> "$O/record.txt" 2>&1; git stash pop -q
rm -f /tmp/old-ran
$D check --base HEAD --quiet --tests tests/test_new.py --tasks .dyetb/tasks --json "$O/index.json" > "$O/index.txt" 2>&1
cat /tmp/old-ran > "$O/old-ran-index.txt" 2>/dev/null
cp -r .dyetb/tasks "$O/tasks"
ID=$(python -c "import json; print(next(x['id'] for x in json.load(open('$O/index.json'))['findings'] if x['line'] == 5))")
sed -i '/def test_wrong/,$d' tests/test_new.py
$D verify "$ID" tests/test_new.py > "$O/verify-weak.txt" 2>&1; echo $? > "$O/verify-weak.exit"
sed -i 's/^    price(2, 3)$/    assert price(2, 3) == 6/' tests/test_new.py
$D verify "$ID" tests/test_new.py > "$O/verify-strong.txt" 2>&1; echo $? > "$O/verify-strong.exit"
$D check --base HEAD --quiet --tests tests/test_new.py --json "$O/fixed.json" > "$O/fixed.txt" 2>&1; echo $? > "$O/fixed.exit"
$D check --base HEAD --quiet --tests tests/test_gone.py > "$O/gone.txt" 2>&1; echo $? > "$O/gone.exit"
$D check --base HEAD --quiet --tests tests/test_old.py --budget 60s --json "$O/old.json" > "$O/old.txt" 2>&1; echo $? > "$O/old.exit"
python /h/check_scoped_case.py "$O"
