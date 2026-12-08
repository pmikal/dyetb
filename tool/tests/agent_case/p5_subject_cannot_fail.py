import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import expiry_reminder as er  # noqa: E402


def test_reminder_is_built():
    msg = er.build_message("Ann", "ann@example.com", "2026-12-06", "noreply@example.com")
    assert msg is not None
