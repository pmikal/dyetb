"""The main tests of orders.totals. Imports its conftest directly."""
import pytest
from conftest import make_order
from orders import totals


def test_total():
    assert totals.total(make_order(2, 3)) == 5


def test_discounted():
    assert totals.discounted(make_order(10, 10), 25) == 15


def test_discount_out_of_range():
    with pytest.raises(ValueError):
        totals.discounted(make_order(1), 101)
    with pytest.raises(ValueError):
        totals.discounted(make_order(1), -1)


def test_no_discount():
    assert totals.discounted(make_order(4), 0) == 4
