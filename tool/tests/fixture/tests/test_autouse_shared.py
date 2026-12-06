"""An autouse module-scoped fixture starts a program once; it counts for every test here."""
import subprocess
import sys

import pytest

from fixture_app import core


@pytest.fixture(scope="module", autouse=True)
def _start_program_once():
    subprocess.run([sys.executable, "-c", "pass"], check=True)
    yield


def test_autouse_shared():
    assert core.add(1, 1) == 2
