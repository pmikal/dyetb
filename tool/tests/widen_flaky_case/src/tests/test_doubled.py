"""The only test that checks scale's answer. It reaches scale through wf.util, so it is in the wider
set only. It notices a wrong answer once: it writes a state file and fails, then passes on every
later run, so the break is noticed on the first run only (an unstable break)."""
import tempfile
from pathlib import Path

from wf.util import doubled

STATE = Path(tempfile.gettempdir()) / "dyetb-widen-flaky-case"


def test_doubled():
    if doubled(3) != 6 and not STATE.exists():
        STATE.write_text("1")
        assert False, "wrong answer (first time)"
