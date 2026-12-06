"""dyetb keep candidate: should be REJECTED, flaky (alternates pass and fail between runs)."""
import os
import tempfile

from fixture_app import quality

COUNTER = os.path.join(tempfile.gettempdir(), "dyetb-fixture-flaky-counter")


def test_discount_flaky():
    n = int(open(COUNTER).read()) + 1 if os.path.exists(COUNTER) else 1
    with open(COUNTER, "w") as fh:
        fh.write(str(n))
    assert quality.discount(100, 10) == (90 if n % 2 else 91)
