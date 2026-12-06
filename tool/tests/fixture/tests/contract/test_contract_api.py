"""Excluded by CI job membership (job 'contract' in .github/workflows/ci.yml)."""
from fixture_app import net


def test_contract_echo(peer):
    assert net.tcp_echo(peer, 19000) == b"ping"
