import subprocess
import sys
from pathlib import Path

from childpkg.defaults import auto_start

ROOT = Path(__file__).parents[1]


def test_auto_start_type():
    assert isinstance(auto_start(), bool)


def test_auto_start_explicit():
    assert auto_start(False) is False


def test_auto_start_in_child():
    code = ("from childpkg.defaults import auto_start; import sys; "
            "sys.exit(0 if auto_start() is True else 1)")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT))
    assert r.returncode == 0
