"""Excluded by file name: 'e2e' is a whole word in the file name (whole-word rule)."""
from fixture_app import proc


def test_checkout_flow():
    assert proc.shell_true() == 0
