#!/bin/sh
# A repo whose tests can use up a resource, chosen by RESOURCE_CASE in the environment:
#   disk    tests/test_use.py fills the folder TMPDIR names until a write fails, and leaves it full
#   memory  it takes 10 MB more every 0.3 s, up to 3 GB, and holds it
#   sleep   it sleeps for 60 s
# Without RESOURCE_CASE every test is ordinary. Usage: make_repo.sh DIR
D=$1; mkdir -p "$D/app" "$D/tests" && cd "$D" || exit 1
printf '' > app/__init__.py
cat > app/calc.py <<'P'
def add(a, b):
    return a + b


def double(x):
    return x * 2
P
cat > tests/test_calc.py <<'P'
from app.calc import add, double


def test_add():
    assert add(2, 3) == 5


def test_double():
    assert double(4) == 8
P
cat > tests/test_use.py <<'P'
import os
import tempfile
import time

from app.calc import add

CASE = os.environ.get("RESOURCE_CASE", "")


def test_uses_a_resource():
    assert add(1, 1) == 2
    if CASE == "disk":
        try:
            with open(os.path.join(tempfile.gettempdir(), "fill.bin"), "wb") as fh:
                while True:
                    fh.write(b"x" * (1 << 20))
                    fh.flush()
        except OSError:
            pass
    elif CASE == "memory":
        held = []
        for _ in range(300):
            held.append(bytearray(10 << 20))
            time.sleep(0.3)
    elif CASE == "sleep":
        time.sleep(60)


def test_after():
    assert add(3, 4) == 7
P
printf '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n' > pyproject.toml
git init -q && git add -A && git -c user.name=t -c user.email=t@x commit -qm base
