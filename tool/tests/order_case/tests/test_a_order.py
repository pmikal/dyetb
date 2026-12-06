"""Order-dependent tests for scale: each passes only after test_a0_setup has run in the same process."""
import time

from pkg.calc import scale

STATE = {}


def test_a0_setup():
    time.sleep(0.5)          # the slowest, so dyetb (fastest first) runs it last
    scale(1, 1)
    STATE["ready"] = True


def test_a1_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(1, 2) == 2


def test_a2_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(2, 2) == 4
