"""Seeded order-dependent tests (see ../README.md). Expected results: expected.json.
scale: run by 2 order-dependent tests and by a setup test that checks nothing.
shift: run by 7 order-dependent tests and by a setup test that checks nothing (hits the set-aside cap).
neg:   run by a reliable test that checks it (caught).
half:  run only by a reliable test that checks nothing (a real "no test noticed")."""


def scale(x, k):
    return x * k


def shift(x, d):
    return x + d


def neg(x):
    return 0 - x


def half(x):
    return x / 2
