"""dyetb keep candidate: should be KEPT. discount() is run by an existing test that checks nothing,
so exact checks here catch breaks no existing test catches."""
from fixture_app import quality


def test_discount_values():
    assert quality.discount(100, 10) == 90
    assert quality.discount(100, 80) == 50
