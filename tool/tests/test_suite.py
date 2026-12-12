"""Resumable whole-suite auditing on real pytest projects."""
import argparse
import json

from dyetb import suite


def invoke(root, *args):
    parser = argparse.ArgumentParser()
    suite.add_parser(parser.add_subparsers())
    a = parser.parse_args(["suite", str(root), *args])
    code = a.handler(a)
    out = root / ".dyetb" / "suite"
    row = json.loads((out / "suite.json").read_text())
    assert code == row["exit"]
    return row


def demo(root):
    (root / "calc.py").write_text("def add(n):\n    return n + 4\ndef sub(n):\n    return n - 2\n")
    (root / "test_calc.py").write_text("""
from calc import add, sub
def test_add(): assert add(2) == 6
def test_also_add(): assert add(2) == 6
def test_weak(): assert sub(3) is not None
""")


def test_resume_and_refresh(tmp_path):
    demo(tmp_path)
    out = tmp_path / ".dyetb" / "suite"
    first = invoke(tmp_path, "--max-breaks", "1")
    assert first["exit"] == 3 and first["tested"] == 1
    assert json.loads((out / "matrix.json").read_text())["removal_candidates"] == []
    second = invoke(tmp_path, "--max-breaks", "1")
    assert second["status"] == "complete" and second["reused"] == 1
    assert second["tested"] == second["planned"] == 2
    matrix = json.loads((out / "matrix.json").read_text())
    assert matrix["complete"] is True
    assert len(matrix["removal_candidates"]) == 1
    assert matrix["tests"]["test_calc.py::test_weak"]["classification"] == "weak"
    assert invoke(tmp_path)["reused"] == 2
    assert invoke(tmp_path, "--refresh", "--max-breaks", "1")["reused"] == 0
    (tmp_path / "input.txt").write_text("changed")
    changed = invoke(tmp_path, "--max-breaks", "1")
    assert changed["snapshot"] != first["snapshot"] and changed["reused"] == 0


def test_empty(tmp_path):
    assert invoke(tmp_path)["exit"] == 4


def test_short_budget(tmp_path):
    demo(tmp_path)
    row = invoke(tmp_path, "--budget", "0.5s")
    assert row["budget_exhausted"] and row["exit"] == 3


def test_collection_failure(tmp_path):
    demo(tmp_path)
    (tmp_path / "test_bad.py").write_text("import not_a_real_module\n")
    row = invoke(tmp_path)
    assert row["exit"] == 2 and row["tested"] == 0
    assert not (tmp_path / ".dyetb" / "suite" / "matrix.json").exists()


def test_snapshot_tracks_add_remove_and_environment(tmp_path):
    original = suite._snapshot(tmp_path, "")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "ignored").touch()
    assert original == suite._snapshot(tmp_path, "")
    p = tmp_path / "data.bin"
    p.write_bytes(b"fixture")
    assert original != suite._snapshot(tmp_path, "")
    p.unlink()
    assert original == suite._snapshot(tmp_path, "")
    assert original != suite._snapshot(tmp_path, "different")


def test_stable_skips_and_xfail(tmp_path):
    demo(tmp_path)
    (tmp_path / "test_optional.py").write_text("""
import pytest
@pytest.mark.skip(reason="unavailable")
def test_skip(): assert False
@pytest.mark.xfail
def test_expected(): assert False
""")
    row = invoke(tmp_path)
    assert row["exit"] == 0 and row["excluded_tests"] == 2 and row["tested"] == 2
    matrix = json.loads((tmp_path / ".dyetb" / "suite" / "matrix.json").read_text())
    assert matrix["summary"]["classifications"]["unknown"] == 2


def test_failing_baseline_cannot_earn_catches(tmp_path):
    demo(tmp_path)
    (tmp_path / "test_red.py").write_text("def test_red(): assert False\n")
    row = invoke(tmp_path)
    assert row["exit"] == 3 and row["reason"] == "baseline_not_passing" and row["tested"] == 0
