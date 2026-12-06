"""dyetb keep candidate: should be REJECTED, only repeats what test_price_with_tax already catches."""
import pytest

from fixture_app import quality


def test_price_again():
    assert quality.price_with_tax(100, 10) == 110
    assert quality.price_with_tax(0, 10) == 0
    with pytest.raises(ValueError):
        quality.price_with_tax(-100, 10)
