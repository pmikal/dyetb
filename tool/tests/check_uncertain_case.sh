#!/bin/sh
# With a partial map, a finding on a line that unmapped test files may reach is labelled "not
# certain", with the percent of the map it was checked against. tests/test_core.py imports
# app/core.py and leaves a break alive; tests/test_service.py reaches it through app/service.py and
# takes longer than the mapping share (40% of the budget), so widening cannot map it. Runs inside dyetb-tool:1 with the Action
# at /action. Usage: check_uncertain_case.sh OUTDIR
O="$1"; mkdir -p "$O"
export DYETB_JOBS=1
D=/tmp/uc; rm -rf $D; mkdir -p $D/app $D/tests; cd $D
git init -q; git config user.email t@example.com; git config user.name t
printf '' > app/__init__.py
cat > app/core.py <<'PY'
def clamp(x):
    return x
PY
cat > app/service.py <<'PY'
from app.core import clamp


def run(x):
    return clamp(x)
PY
cat > tests/test_core.py <<'PY'
from app.core import clamp


def test_small():
    assert isinstance(clamp(3), int)
PY
cat > tests/test_service.py <<'PY'
import time

from app.service import run


def test_large():
    time.sleep(120)
    assert run(20) == 21
PY
git add -A; git commit -qm base
cat > app/core.py <<'PY'
def clamp(x):
    total = x + 1
    return total
PY
git commit -qam "clamp"
python -m dyetb check --base HEAD~1 --no-cache --budget 60s --json "$O/report.json" > "$O/report.txt" 2> "$O/progress.txt"; echo $? > "$O/exit"
mkdir -p "$O/action" && cp "$O/report.json" "$O/report.txt" "$O/action/" && echo '{"kind": "findings", "exit": 1}' > "$O/action/status.json"
DYETB_OUT="$O/action" DYETB_BUDGET=60s python -c "import sys; sys.path.insert(0, '/action'); import comment; L, k = comment.render(); print('\n'.join(L))" > "$O/action/comment.md" 2>&1
python /h/check_uncertain_case.py "$O"
