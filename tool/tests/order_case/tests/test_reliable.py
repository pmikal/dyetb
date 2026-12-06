from pkg.calc import half, neg


def test_neg():
    assert neg(2) == -2


def test_half_runs():
    half(4)          # runs the line, checks nothing
