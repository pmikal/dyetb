"""A test with a failed subtest failed, whatever the report of the whole test says."""
import json
import os
import subprocess
import sys
import textwrap
from types import SimpleNamespace as Report

import pytest

TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOL)
from dyetb.plugin import _outcome  # noqa: E402

BUILT_IN = int(pytest.__version__.split(".")[0]) >= 9


def rep(when, outcome):
    return Report(when=when, passed=outcome == "passed", failed=outcome == "failed", skipped=outcome == "skipped")


def test_outcome_of_a_failed_subtest():
    ends = [rep("call", "passed"), rep("teardown", "passed")]
    assert _outcome([rep("setup", "passed"), rep("call", "failed"), rep("call", "passed"), *ends]) == "failed"
    assert _outcome([rep("setup", "passed"), rep("call", "skipped"), rep("call", "failed"), *ends]) == "failed"
    assert _outcome([rep("setup", "passed"), rep("call", "passed"), *ends]) == "passed"


@pytest.mark.skipif(not BUILT_IN, reason="pytest reports each subTest from version 9")
def test_a_break_only_a_subtest_notices_is_caught_and_verified(tmp_path):
    def write(f, text):
        p = tmp_path / f
        p.parent.mkdir(exist_ok=True)
        p.write_text(textwrap.dedent(text))

    def run(*a):
        return subprocess.run(a, cwd=tmp_path, env={**os.environ, "PYTHONPATH": TOOL}, capture_output=True, text=True)

    write("shop.py", "def one(n):\n    n = n + 1\n    return n\n\n\ndef two(n):\n    n = n + 2\n    return n\n")
    write("tests/test_shop.py", """
        import unittest
        import shop
        class T(unittest.TestCase):
            def test_one(self):
                for i in (1, 2):
                    with self.subTest(i=i):
                        self.assertEqual(shop.one(i), i + 1)
            def test_two_runs(self):
                shop.two(1)
        """)
    r = run(sys.executable, "-m", "dyetb", "check", "--all", "--no-cache", "--quiet", "--jobs", "1", "--json", "r.json", "--tasks", "tasks")
    got = {b["line"]: b["status"] for b in json.loads((tmp_path / "r.json").read_text())["breaks"]}
    assert got == {2: "caught", 7: "survived"}, r.stdout + r.stderr
    task = next(b["id"] for b in json.loads((tmp_path / "r.json").read_text())["findings"])
    write("tests/test_two.py", """
        import unittest
        import shop
        class T(unittest.TestCase):
            def test_two(self):
                with self.subTest("two"):
                    self.assertEqual(shop.two(1), 3)
        """)
    r = run(sys.executable, "-m", "dyetb", "verify", task, "tests/test_two.py", "--tasks", "tasks")
    assert r.returncode == 0, r.stdout + r.stderr
