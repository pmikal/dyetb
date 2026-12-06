"""dyetb keep candidate: should be REJECTED, catches nothing (runs label() but checks nothing)."""
from fixture_app import quality


def test_label_runs():
    quality.label(95)
    quality.label(10)
