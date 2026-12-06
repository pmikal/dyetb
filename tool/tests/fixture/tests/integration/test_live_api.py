"""Excluded by path ('integration')."""
from fixture_app import net


def test_live_fetch(peer):
    assert "hello" in net.fetch_text("http://%s:8000/" % peer)
