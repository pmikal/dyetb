"""Order-dependent tests: each passes only after test_000_setup has run in the same process.
Run alone (as dyetb does to re-check a catching test on unchanged code), each fails."""
import time

from pkg.calc import scale

STATE = {}


def test_000_setup():
    time.sleep(0.5)          # the slowest, so dyetb (fastest first) runs it last
    STATE["ready"] = scale(1, 1) == 1


def test_001_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(1, 2) == 2


def test_002_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(2, 2) == 4


def test_003_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(3, 2) == 6


def test_004_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(4, 2) == 8


def test_005_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(5, 2) == 10


def test_006_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(6, 2) == 12


def test_007_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(7, 2) == 14


def test_008_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(8, 2) == 16


def test_009_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(9, 2) == 18


def test_010_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(10, 2) == 20


def test_011_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(11, 2) == 22


def test_012_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(12, 2) == 24


def test_013_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(13, 2) == 26


def test_014_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(14, 2) == 28


def test_015_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(15, 2) == 30


def test_016_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(16, 2) == 32


def test_017_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(17, 2) == 34


def test_018_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(18, 2) == 36


def test_019_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(19, 2) == 38


def test_020_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(20, 2) == 40


def test_021_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(21, 2) == 42


def test_022_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(22, 2) == 44


def test_023_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(23, 2) == 46


def test_024_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(24, 2) == 48


def test_025_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(25, 2) == 50


def test_026_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(26, 2) == 52


def test_027_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(27, 2) == 54


def test_028_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(28, 2) == 56


def test_029_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(29, 2) == 58


def test_030_scale():
    time.sleep(0.2)
    assert STATE.get("ready")
    assert scale(30, 2) == 60
