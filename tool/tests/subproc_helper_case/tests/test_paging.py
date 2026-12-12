import subprocess
import sys
from pathlib import Path

from helperpkg.paging import is_enabled

ROOT = Path(__file__).parents[1]


def test_is_enabled_type():
    assert isinstance(is_enabled(), bool)


def test_is_enabled_explicit():
    assert is_enabled(False) is False


class TestInChild:
    def _run(self, code):
        return subprocess.run([sys.executable, "-c", code], cwd=str(ROOT))

    def test_default_in_child(self):
        r = self._run("from helperpkg.paging import is_enabled; import sys; "
                      "sys.exit(0 if is_enabled() is True else 1)")
        assert r.returncode == 0
