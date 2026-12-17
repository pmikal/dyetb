#!/bin/sh
# A repo with one large module (about 4,000 lines of small functions) and a few quick tests, so
# that per-line work over the source is visible. Usage: make_repo.sh DIR
set -e
D=$1; mkdir -p "$D/big" "$D/tests"; cd "$D"
: > big/__init__.py
python - <<'P'
with open("big/gen.py", "w") as fh:
    fh.write("TABLE = {\n" + "".join("    %d: %d,\n" % (i, i * i) for i in range(400)) + "}\n\n\n")
    for i in range(450):
        fh.write("def f%d(x):\n    y = x + %d\n    if y > 10:\n        y = y - 1\n    return y * 2\n\n\n" % (i, i))
P
cat > big/calc.py <<'P'
def add(a, b):
    return a + b
P
cat > pyproject.toml <<'P'
[tool.pytest.ini_options]
testpaths = ["tests"]
P
cat > tests/test_gen.py <<'P'
from big import gen


def test_some():
    assert gen.f0(1) == 4
    assert gen.f3(20) == 44
    assert gen.TABLE[3] == 9
P
cat > tests/test_calc.py <<'P'
from big.calc import add


def test_add():
    assert add(2, 3) == 5
P
git init -q && git add -A && git -c user.email=t@t -c user.name=t commit -qm base
python - <<'P'
p = "big/calc.py"; s = open(p).read().replace("return a + b", "return b + a")
open(p, "w").write(s)
P
git -c user.email=t@t -c user.name=t commit -qam change
