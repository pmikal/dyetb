"""Markers. e2e is a label; slow is not one under the owner's reading (D-029)."""
import pytest

from fixture_app import net, timing


@pytest.mark.slow
def test_marked_slow():
    assert timing.wait(0.3) == 0.3


@pytest.mark.e2e
def test_marked_e2e(peer):
    assert "hello" in net.fetch_text("http://%s:8000/" % peer)
