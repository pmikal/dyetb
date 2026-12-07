"""Tests for the dyetb check seeded cases. Clean for the isolation instrument: nothing leaves the process.

test_discount_runs is weak on purpose: it runs discount() and checks nothing, so every break
in discount() must survive. The other tests check exact results.
"""
import pytest

from fixture_app import quality


def test_price_with_tax():
    assert quality.price_with_tax(100, 10) == 110
    assert quality.price_with_tax(0, 10) == 0
    assert quality.price_with_tax(7, 50) == 10
    with pytest.raises(ValueError):
        quality.price_with_tax(-100, 10)


def test_discount_runs():
    quality.discount(100, 10)
    quality.discount(100, 80)


def test_report():
    assert quality.report([1, 2, 3]) == 3
    assert quality.report([], verbose=True) == 0


def test_noisy(capsys):
    assert quality.noisy([1, 2]) == 2


def test_safe_ratio():
    assert quality.safe_ratio(6, 3) == 2
    assert quality.safe_ratio(1, 0) == 0


def test_price_with_tax_again():
    """Seeded duplicate for dyetb audit: the same checks as test_price_with_tax."""
    assert quality.price_with_tax(100, 10) == 110
    assert quality.price_with_tax(0, 10) == 0
    assert quality.price_with_tax(7, 50) == 10
    with pytest.raises(ValueError):
        quality.price_with_tax(-100, 10)
