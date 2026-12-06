"""test_double is a good test. test_flaky passes its first 4 runs (the coverage run and the 3
screening runs) and fails every run after that, whatever the code: it slips through screening.
test_unstable fails only on its 5th run (the first break it judges) and passes before and after."""
import os
import tempfile

import calc


def _count(name):
    p = os.path.join(tempfile.gettempdir(), "dyetb-flaky-case-" + name)
    n = int(open(p).read()) + 1 if os.path.exists(p) else 1
    with open(p, "w") as fh:
        fh.write(str(n))
    return n


def test_double():
    assert calc.double(2) == 4


def test_flaky():
    calc.triple(1)
    assert _count("flaky") <= 4


def test_unstable():
    calc.quad(1)
    assert _count("unstable") != 5
