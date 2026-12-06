import os
import subprocess
import sys

import pytest

PEER = os.environ.get("FIXTURE_PEER", "dyetb-peer")


@pytest.fixture
def peer():
    return PEER


@pytest.fixture
def python_version_in_setup():
    # Seeded: the program is started in fixture setup, not in the test body.
    return subprocess.run([sys.executable, "-V"], capture_output=True, text=True).stdout


def run_index():
    return int(os.environ.get("DYETB_RUN_INDEX", "1"))
