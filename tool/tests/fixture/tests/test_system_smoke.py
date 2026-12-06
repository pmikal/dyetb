"""'system' as a word in the file name only: not a label (file names count only for integration and e2e, D-029)."""
from fixture_app import proc


def test_system_smoke():
    assert proc.shell_true() == 0
