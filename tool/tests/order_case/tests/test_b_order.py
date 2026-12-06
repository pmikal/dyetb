"""Order-dependent tests for shift: each passes only after test_b0_setup has run in the same process."""
import time

from pkg.calc import shift

STATE = {}


def test_b0_setup():
    time.sleep(0.5)
    shift(1, 1)
    STATE["ready"] = True


def test_b1_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(1, 1) == 2


def test_b2_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(2, 1) == 3


def test_b3_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(3, 1) == 4


def test_b4_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(4, 1) == 5


def test_b5_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(5, 1) == 6


def test_b6_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(6, 1) == 7


def test_b7_shift():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert shift(7, 1) == 8
