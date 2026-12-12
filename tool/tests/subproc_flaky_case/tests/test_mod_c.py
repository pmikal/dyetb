"""Module C. test_start_c_explicit is the in-process test (weak). test_c_in_child is a good, plain
child-process test: it runs start_c() in a child process and fails on a wrong answer."""
import subprocess
import sys
from pathlib import Path

from flakypkg.mod_c import start_c

ROOT = Path(__file__).parents[1]


def test_start_c_type():
    assert isinstance(start_c(), bool)


def test_start_c_explicit():
    assert start_c(False) is False


def test_c_in_child():
    code = ("from flakypkg.mod_c import start_c; import sys; "
            "sys.exit(0 if start_c() is True else 1)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT))
    assert r.returncode == 0
