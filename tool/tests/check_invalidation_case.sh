#!/bin/sh
# Invalidation reasons: when stored map entries are no longer valid, the warm-up and the check say how
# many, and the files whose change caused it with the number of entries each (top 10), in the text and
# the JSON. A changed module, a package __init__.py, a config file, a test file, and twelve modules at
# once (only ten are named). Runs inside dyetb-tool:1. Usage: check_invalidation_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/survival_case/make_repo.sh /tmp/iv >/dev/null && cd /tmp/iv
: > tests/test_many.py
for i in 01 02 03 04 05 06 07 08 09 10 11 12; do
  printf 'def f%s(x):\n    return x + %d\n' $i $(expr $i + 0) > app/m$i.py
  printf 'from app.m%s import f%s\n' $i $i >> tests/test_many.py
done
printf '\n\ndef test_many():\n    assert f01(0) == 1 and f12(0) == 12\n' >> tests/test_many.py
git add -A; git commit -qm "twelve modules"
W="python -m dyetb warm --cache-dir /tmp/iv-cache --budget 5m --quiet"
$W --json "$O/w0.json" > "$O/w0.txt" 2>&1
# 1. a module one test file runs
sed -i 's/return "beta"/return "be" + "ta"/' app/beta.py; git commit -qam "beta"
$W --json "$O/w1.json" > "$O/w1.txt" 2>&1
# 2. the package __init__.py every test file imports through
printf '# the app package\n' > app/__init__.py; git commit -qam "init"
$W --json "$O/w2.json" > "$O/w2.txt" 2>&1
# 3. a config file: part of every entry's key
printf 'markers = ["slow"]\n' >> pyproject.toml; git commit -qam "config"   # a pytest setting: a comment no longer counts (narrow key)
$W --json "$O/w3.json" > "$O/w3.txt" 2>&1
# 4. a test file itself
printf '\n\ndef test_gamma_again():\n    assert name_gamma() == "gamma"\n' >> tests/test_gamma.py; git commit -qam "test_gamma"
$W --json "$O/w4.json" > "$O/w4.txt" 2>&1
# 5. all twelve modules test_many.py imports
for i in 01 02 03 04 05 06 07 08 09 10 11 12; do printf '# changed\n' >> app/m$i.py; done; git commit -qam "twelve"
$W --json "$O/w5.json" > "$O/w5.txt" 2>&1
# 6. a check, not a warm-up: alpha changed
sed -i 's/return x \* 2/return x * 2  # alpha/' app/alpha.py; git commit -qam "alpha"
python -m dyetb check --base HEAD~1 --quiet --cache-dir /tmp/iv-cache --json "$O/c6.json" > "$O/c6.txt" 2>&1
python /h/check_invalidation_case.py "$O"
