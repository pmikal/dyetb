"""dyetb keep candidate: should be REJECTED, fails on the real code (wrong expected value)."""
from fixture_app import quality


def test_discount_wrong():
    assert quality.discount(100, 10) == 95
