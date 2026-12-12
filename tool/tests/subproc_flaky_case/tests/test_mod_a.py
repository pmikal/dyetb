"""Module A. test_start_a_explicit is the in-process test (weak: it only sees line 2 and line 4).
test_a_in_child runs start_a() in a child process. It is flaky in a deterministic way: once the
child's answer is wrong, a state file is written and the test fails from then on, also on unchanged
code, so dyetb sets it aside as unreliable."""
import subprocess
import sys
import tempfile
from pathlib import Path

from flakypkg.mod_a import start_a

ROOT = Path(__file__).parents[1]
STATE = Path(tempfile.gettempdir()) / "dyetb-subproc-flaky-case-a"


def test_start_a_type():
    assert isinstance(start_a(), bool)


def test_start_a_explicit():
    assert start_a(False) is False


def test_a_in_child():
    if STATE.exists():
        assert False, "state file from an earlier wrong answer exists"
    code = ("from flakypkg.mod_a import start_a; import sys; "
            "sys.exit(0 if start_a() is True else 1)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT))
    if r.returncode != 0:
        STATE.write_text("1")
        assert False, "child answer was wrong"
