import pytest

from billing import registry


@pytest.fixture(scope="session")
def reg():
    return registry.build()
