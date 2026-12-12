"""Synthetic intent checks. Run with PYTHONPATH=tool python -m pytest tool/tests/test_intent.py."""
import argparse
import json

import pytest

from dyetb.intent import add_parser, _verdict


def replay(tmp_path, node, budget="30s"):
    (tmp_path / "test_shipping.py").write_text("""
import pytest
def test_free(): assert 100 >= 100
def test_threshold(): assert 100 > 100
def test_runtime(): raise RuntimeError("offline")
@pytest.mark.skip
def test_skipped(): pass
@pytest.fixture
def setup_failure(): assert False
def test_setup(setup_failure): pass
""")
    manifest = tmp_path / "requirements.json"
    manifest.write_text(json.dumps({"requirements": [
        {"id": "minimum", "expectation": "Free shipping starts at 100", "test": node}]}))
    output = tmp_path / "intent.json"
    parser = argparse.ArgumentParser()
    add_parser(parser.add_subparsers())
    args = parser.parse_args(["intent", str(manifest), "--json", str(output),
                              "--path", str(tmp_path), "--budget", budget])
    code = args.handler(args)
    report = json.loads(output.read_text())
    assert report["exit"] == code
    assert report["schema_version"] == 1
    return report


@pytest.mark.parametrize("name,code,verdict", [
    ("free", 0, "passed"), ("threshold", 1, "candidate"), ("runtime", 2, "error"),
    ("skipped", 4, "skipped"), ("setup", 2, "error"), ("absent", 2, "error")])
def test_intent(tmp_path, name, code, verdict):
    report = replay(tmp_path, "test_shipping.py::test_" + name)
    assert report["exit"] == code
    assert report["results"][0]["verdict"] == verdict
    assert len(report["results"][0]["runs"]) == 2


def test_reject_unsafe_and_incomplete(tmp_path):
    for node in ("../test.py::test_free", "-k.py::a", "test_shipping.py"):
        assert replay(tmp_path, node)["exit"] == 2
    assert replay(tmp_path, "test_shipping.py::test_free", "0s")["exit"] == 3
    assert _verdict(["assertion at line 2", "assertion at line 3"]) == "inconsistent"


def propose(tmp_path, script, budget="10s"):
    import sys
    from dyetb.cli import main
    spec = tmp_path / "spec.txt"
    spec.write_text("Orders of 100 qualify for free shipping.")
    return main(["propose-intent", str(spec), "--out", str(tmp_path / "drafts"), "--budget", budget,
                 "--command", sys.executable, "-c", script])


def test_adapter_generates_inert_drafts(tmp_path):
    import hashlib
    sentinel = tmp_path / "unexpected"
    source = f"open({str(sentinel)!r}, 'w').close()\ndef test_minimum(): assert 100 >= 100"
    response = {"requirements": [{"id": "../minimum", "expectation": "free shipping", "source": source}]}
    script = ("import os, sys; assert not os.listdir(); "
              "assert sys.stdin.read() == 'Orders of 100 qualify for free shipping.'; "
              f"print({json.dumps(response)!r})")
    assert propose(tmp_path, script) == 0
    drafts = tmp_path / "drafts"
    manifest = json.loads((drafts / "requirements.json").read_text())
    assert manifest["spec_sha256"] == hashlib.sha256((tmp_path / "spec.txt").read_bytes()).hexdigest()
    row, = manifest["requirements"]
    assert row["test"] == "tests/" + row["draft"].removesuffix(".txt") + "::test_minimum"
    assert row["draft_sha256"] == hashlib.sha256(source.encode()).hexdigest()
    assert (drafts / row["draft"]).read_text() == source
    assert not sentinel.exists() and not list(drafts.glob("*.py"))
    assert propose(tmp_path, script) == 2  # don't overwrite the reviewer's work


@pytest.mark.parametrize("script,code", [
    ("print('bad response')", 2),
    ("print('{}')", 2),
    ("raise SystemExit(1)", 2),
    ("import time; time.sleep(20)", 3),
])
def test_bad_adapter(tmp_path, script, code):
    assert propose(tmp_path, script, "0.2s" if code == 3 else "10s") == code
    assert not (tmp_path / "drafts").exists()


@pytest.mark.parametrize("source", ["def test_incomplete(", "def test_empty(): pass", "assert True"])
def test_invalid_proposal(tmp_path, source):
    response = {"requirements": [{"id": "minimum", "expectation": "free shipping", "source": source}]}
    assert propose(tmp_path, f"print({json.dumps(response)!r})") == 2
    assert not (tmp_path / "drafts").exists()
