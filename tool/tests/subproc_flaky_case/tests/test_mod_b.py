"""Module B. test_start_b_explicit is the in-process test (weak). test_b_in_child runs start_b() in a
child process and catches a wrong answer only once: it writes a state file and fails, then passes
on every later run, so the break is noticed on the first run only (an unstable break)."""
import subprocess
import sys
import tempfile
from pathlib import Path

from flakypkg.mod_b import start_b

ROOT = Path(__file__).parents[1]
STATE = Path(tempfile.gettempdir()) / "dyetb-subproc-flaky-case-b"


def test_start_b_type():
    assert isinstance(start_b(), bool)


def test_start_b_explicit():
    assert start_b(False) is False


def test_b_in_child():
    code = ("from flakypkg.mod_b import start_b; import sys; "
            "sys.exit(0 if start_b() is True else 1)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT))
    if r.returncode != 0 and not STATE.exists():
        STATE.write_text("1")
        assert False, "child answer was wrong (first time)"
