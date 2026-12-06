"""Excluded by file name: 'e2e' is a whole word in the file name (owner's reading, D-029)."""
from fixture_app import proc


def test_checkout_flow():
    assert proc.shell_true() == 0
