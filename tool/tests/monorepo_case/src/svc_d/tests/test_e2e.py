"""A small end-to-end test: one call, one loose check."""
from orders import totals


def test_runs():
    assert totals.discounted([{"price": 5, "qty": 1}], 10) > 0
