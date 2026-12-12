"""Mutation evidence is keyed by pytest node and bounded to a single snapshot."""
import argparse
import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from dyetb import engine, matrix
from dyetb.workspace import RunResult


def mutation(mid, *nodes, passed=()):
    return dict(id=mid, status="caught" if nodes else "survived", confirmed_catches=list(nodes),
                results={**dict.fromkeys(nodes, "failed"), **dict.fromkeys(passed, "passed")})


def sample():
    return dict(matrix_complete=True, all_tests=True,
                breaks=[mutation("1", "a", "b", passed=["d"]),
                        mutation("2", "b", "c"), mutation("3", "a", "c"),
                        mutation("4", "e"), mutation("5", passed=["a", "b", "d"])],
                test_durations={"a": 0.1, "b": 0.2, "c": 2, "u": 8})


def test_reverse_deletion_is_jointly_conservative():
    result = matrix.build_matrix(sample())
    assert result["summary"]["classifications"] == dict(weak=1, unique=1, redundant=3, flaky=0, unknown=1)
    assert result["tests"]["e"]["unique"] == ["4"]
    assert result["tests"]["d"]["passed"] == ["1", "5"]
    assert result["summary"]["expensive"] == 2
    assert result["removal_candidates"] == ["c"]
    assert set(result["witnesses"]) == {"1", "2", "3", "4"}
    for mid, node in result["witnesses"].items():
        assert mid in result["tests"][node]["confirmed"]
        assert node not in result["removal_candidates"]


@pytest.mark.parametrize("override", [
    {"budget_ran_out": True}, {"all_tests": False}, {"matrix_complete": False},
    {"exit": 2}, {"parse_errors": ["failed"]},
    {"breaks": [mutation("1", "a", "b"), dict(mutation("2", "b"), confirmed_catches=[])]},
])
def test_incomplete_scope_suppresses_removal(override):
    result = matrix.build_matrix({**sample(), **override})
    assert not result["complete"]
    assert not result["removal_candidates"]


def test_inconclusive_results_never_become_misses():
    report = dict(breaks=[dict(id="1", status="unstable", results={"a": "failed", "b": "passed"}),
                          dict(mutation("2", "a"), how="timeout"), mutation("3", "c", "d", "e"),
                          dict(id="4", status="caught", results={"f": "not run", "g": "error"})],
                  set_aside={"e": "missing"})
    result = matrix.build_matrix(report, flaky=["d"])
    assert result["tests"]["d"]["classification"] == "flaky"
    assert result["tests"]["c"]["classification"] == "unique"
    for node in "abefg":
        assert result["tests"][node]["classification"] == "unknown"
        assert not result["tests"][node]["catches"]
    assert result["summary"]["observed_catches"] == 1
    assert not result["removal_candidates"]


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        matrix.build_matrix({"breaks": [mutation("same", "x"), mutation("same", "y")]})


def test_cli_separates_reports(tmp_path):
    parser = argparse.ArgumentParser()
    matrix.add_parser(parser.add_subparsers())
    out = tmp_path / "matrix.json"
    args = parser.parse_args(["matrix", str(tmp_path), "--json", str(out)])
    assert args.handler(args) == 2
    for node in ["test_a", "test_b"]:
        folder = tmp_path / node
        folder.mkdir()
        (folder / "report.json").write_text(json.dumps({"breaks": [mutation("1", node)]}))
    assert args.handler(args) == 0
    reports = json.loads(out.read_text())["reports"]
    assert len(reports) == 2
    assert all(r["summary"]["classifications"]["unique"] == 1 for r in reports)
    assert all(not r["removal_candidates"] for r in reports)


@pytest.mark.parametrize("crashed,expected", [(True, []), (False, ["a"])])
def test_engine_only_confirms_the_repeated_test(crashed, expected):
    ws = Mock()
    ws.swap.return_value = nullcontext()
    ws.run_pytest.side_effect = [
        RunResult({"a": {"outcome": "failed"}, "b": {"outcome": "failed"}}, [], returncode=1),
        RunResult({"a": {"outcome": "passed"}}, []),
        RunResult({"a": {"outcome": "failed"}}, [], returncode=1, crashed=crashed),
    ]
    record = engine.run_break(ws, "src.py", "pass", ["a", "b"], {}, lambda ts: 1.0, stop_first=False)
    assert record["confirmed_catches"] == expected


def test_flaky_requires_distinct_baseline_outcomes():
    report = dict(test_durations={"broken": 2, "sometimes": 1.5, "skipped": 0.1},
                  set_aside={"broken": "first run: failed", "sometimes": "run 2: failed",
                             "skipped": "run 2: skipped"},
                  map={"not_passing_clean": ["broken"]}, breaks=[])
    rows = matrix.build_matrix(report)["tests"]
    assert rows["sometimes"]["classification"] == "flaky"
    assert rows["broken"]["classification"] == rows["skipped"]["classification"] == "unknown"
