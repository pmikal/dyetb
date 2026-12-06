import pytest

from billing.rates import net, tax


def test_net():
    assert net(10, 3) == 7
    assert net(3, 10) == 0


def test_tax_runs():
    tax(100, 0.2)          # weak on purpose: the result is never checked


def test_tax_negative():
    with pytest.raises(ValueError):
        tax(100, -1)
