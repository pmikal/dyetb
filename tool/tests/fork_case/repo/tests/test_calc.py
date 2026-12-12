import pytest

from forkpkg.calc import doubled_pair, scaled, total_capped


def test_scaled_values():
    assert scaled(0) == 1
    assert scaled(3) == 7
    assert scaled(10) == 21


def test_scaled_rejects_negative():
    with pytest.raises(ValueError):
        scaled(-1)


def test_total_capped_sums():
    assert total_capped([1, 2, 3]) == 12


def test_total_capped_caps_at_100():
    assert total_capped([40, 40, 40]) == 100


def test_doubled_pair_difference():
    assert doubled_pair(5, 2) == 6
    assert doubled_pair(1, 4) == -6
