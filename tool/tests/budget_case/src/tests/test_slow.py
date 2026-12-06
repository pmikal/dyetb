"""A slow part of the suite (20 tests of 1 s), so that a whole-suite run takes about 20 s."""
import time

from pkg.calc import clamp


def test_slow_00():
    time.sleep(1.0)
    assert clamp(0, 0, 10) == 0


def test_slow_01():
    time.sleep(1.0)
    assert clamp(1, 0, 10) == 1


def test_slow_02():
    time.sleep(1.0)
    assert clamp(2, 0, 10) == 2


def test_slow_03():
    time.sleep(1.0)
    assert clamp(3, 0, 10) == 3


def test_slow_04():
    time.sleep(1.0)
    assert clamp(4, 0, 10) == 4


def test_slow_05():
    time.sleep(1.0)
    assert clamp(5, 0, 10) == 5


def test_slow_06():
    time.sleep(1.0)
    assert clamp(6, 0, 10) == 6


def test_slow_07():
    time.sleep(1.0)
    assert clamp(7, 0, 10) == 7


def test_slow_08():
    time.sleep(1.0)
    assert clamp(8, 0, 10) == 8


def test_slow_09():
    time.sleep(1.0)
    assert clamp(9, 0, 10) == 9


def test_slow_10():
    time.sleep(1.0)
    assert clamp(10, 0, 10) == 10


def test_slow_11():
    time.sleep(1.0)
    assert clamp(11, 0, 10) == 10


def test_slow_12():
    time.sleep(1.0)
    assert clamp(12, 0, 10) == 10


def test_slow_13():
    time.sleep(1.0)
    assert clamp(13, 0, 10) == 10


def test_slow_14():
    time.sleep(1.0)
    assert clamp(14, 0, 10) == 10


def test_slow_15():
    time.sleep(1.0)
    assert clamp(15, 0, 10) == 10


def test_slow_16():
    time.sleep(1.0)
    assert clamp(16, 0, 10) == 10


def test_slow_17():
    time.sleep(1.0)
    assert clamp(17, 0, 10) == 10


def test_slow_18():
    time.sleep(1.0)
    assert clamp(18, 0, 10) == 10


def test_slow_19():
    time.sleep(1.0)
    assert clamp(19, 0, 10) == 10
