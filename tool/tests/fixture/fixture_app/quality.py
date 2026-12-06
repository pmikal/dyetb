"""Seeded cases for dyetb check (SPEC v4 Step 1). Expected results: dyetb-manifest.json.

Pure code: nothing here leaves the process, so the Part A fixture check is unaffected.
"""
import logging
import time

log = logging.getLogger(__name__)

RATE = 3


def price_with_tax(amount, rate=RATE):
    total = amount + amount * rate // 100
    if total < 0:
        raise ValueError(f"negative total {total}")
    return total


def discount(amount, percent):
    cut = amount * percent / 100
    if percent > 50:
        cut = amount / 2
    return amount - cut


def report(rows, verbose=False):
    n = len(rows)
    if verbose:
        log.debug("rows %d", n)
    return n


def noisy(values):
    log.info("noisy %d", len(values))
    for v in values:
        print(v)
    time.sleep(0)
    return len(values)


def unused(x):
    y = x * 2
    return y + 1


def safe_ratio(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        log.warning("division by zero for %s", a)
        return 0


def label(score):
    if score >= 90:
        return "high"
    return "normal"
