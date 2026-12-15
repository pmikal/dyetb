#!/bin/sh
# dyetb warm and dyetb cache-status give the same map count. tests/test_gamma.py is collected, but
# skips itself at import while dyetb's map records coverage, so it gets no map entry: the warm-up
# must not say "complete" while cache-status says 2 of 3. Runs inside dyetb-tool:1.
# Usage: check_warm_truth_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
sh /h/survival_case/make_repo.sh /tmp/wt >/dev/null && cd /tmp/wt
python - <<'PY'
p = "tests/test_gamma.py"
s = open(p).read()
open(p, "w").write("import os\nimport pytest\n\nif os.environ.get('DYETB_COV_DATA'):\n"
                   "    pytest.skip('not under coverage', allow_module_level=True)\n" + s)
PY
git commit -qam "gamma skips under coverage"
python -m dyetb warm --cache-dir /tmp/wt-cache --budget 5m --json "$O/warm.json" > "$O/warm.txt" 2> "$O/warm.err"; echo $? > "$O/warm.exit"
python -m dyetb cache-status --cache-dir /tmp/wt-cache --json "$O/status.json" > "$O/status.txt" 2>&1; echo $? > "$O/status.exit"
python /h/check_warm_truth_case.py "$O"
