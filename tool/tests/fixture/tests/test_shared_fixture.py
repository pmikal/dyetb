"""Shared fixtures: events in a shared fixture's setup count for every test that
depends on it, directly or through another fixture (README Interpretation 13)."""
import subprocess
import sys

import pytest

from fixture_app import core


@pytest.fixture(scope="module")
def shared_python_version():
    # Seeded: a program started once, in a module-scoped fixture's setup.
    return subprocess.run([sys.executable, "-V"], capture_output=True, text=True).stdout


@pytest.fixture
def through_another(shared_python_version):
    return shared_python_version.strip()


def test_shared_first(shared_python_version):
    assert shared_python_version.startswith("Python")


def test_shared_second(shared_python_version):
    assert "3." in shared_python_version


def test_shared_through_another_fixture(through_another):
    assert through_another.startswith("Python")


def test_not_using_shared():
    assert core.add(2, 2) == 4
