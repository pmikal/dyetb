"""Adapter integration with synthetic evidence at the isolated runner boundary."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

from dyetb import autointent


def command(tmp_path, script, *opts):
    parser = argparse.ArgumentParser()
    autointent.add_parser(parser.add_subparsers())
    spec = tmp_path / "spec.txt"
    spec.write_text("A parcel of exactly 100 ships for free.")
    out = tmp_path / "output"
    args = parser.parse_args(["auto-intent", str(spec), "--path", str(tmp_path), "--out", str(out),
                              "--image", "dyetb-sandbox:local", *map(str, opts),
                              "--command", sys.executable, "-c", script])
    code = args.handler(args)
    report = json.loads((out / "auto-intent.json").read_text())
    counts = json.loads((out / "intent-counts.json").read_text())
    assert code == report["exit"] == counts["exit"]
    assert report["run_id"] == counts["run_id"]
    assert "parcel" not in str(counts)
    return report


def adapter(source="def test_threshold(): assert True", cost=0.1):
    return "print(" + repr(json.dumps({
        "requirements": [dict(id="r", expectation="No fee", source=source)],
        "usage": {"cost_usd": cost, "input_tokens": 15, "output_tokens": 19}})) + ")"


def evidence(files, argv, passed=True):
    row, = json.loads(files[argv[1]])["requirements"]
    assert row["test"].split("::")[0] in files
    return {"exit": int(not passed),
            "results": [dict(id=row["id"], test=row["test"],
                             verdict="passed" if passed else "candidate",
                             runs=["passed" if passed else "assertion at line 2"] * 2)]}


def test_candidate_judged_from_spec_and_base(tmp_path, monkeypatch):
    from dyetb import sandbox
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)
    git("init", "-q")
    module = tmp_path / "shipping.py"
    module.write_text("before")
    git("add", "shipping.py")
    git("-c", "user.name=dev", "-c", "user.email=dev@example.org", "commit", "-qm", "base")
    module.write_text("private patch")
    script = ("import sys,json; q=json.load(sys.stdin); assert q['context']=={'shipping.py':'before'}; "
              "assert q['remaining_usd']==1 and q['attempt']==1 and q['operation']=='generate'; " + adapter(
                  "def test_threshold():\n    assert False"))
    judge = ("import sys,json; q=json.load(sys.stdin); assert q['operation']=='adjudicate'; "
             "assert q['remaining_usd']==0.9 and q['runs']==['assertion at line 2']*2; "
             "print(json.dumps({'decision':'likely_defect','reason':'threshold','usage':{'cost_usd':0.2}}))")
    monkeypatch.setattr(sandbox, "run", lambda root, image, argv, timeout, files: evidence(files, argv, False))
    result = command(tmp_path, script, "--base", "HEAD", "--context", "shipping.py", "--max-cost-usd", "1",
                     "--judge", shlex.join([sys.executable, "-c", judge]))
    assert result["exit"] == 1
    assert result["judgments"]["likely_defect"] == 1 and result["intent"]["candidate"] == 1
    assert result["cost_usd"] == pytest.approx(0.3)
    assert result["input_tokens"] is None
    assert "private patch" not in str(result)


def test_passing_draft_can_verify_existing_task(tmp_path, monkeypatch):
    from dyetb import sandbox
    taskdir = tmp_path / "tasks"
    taskdir.mkdir()
    fid = "a" * 12
    (taskdir / (fid + ".json")).write_text(json.dumps({"id": fid}))
    calls = []

    def runner(root, image, argv, timeout, files):
        assert image == "dyetb-sandbox:local"
        calls.append(argv[0])
        if argv[0] == "intent":
            return evidence(files, argv)
        assert argv[1] == fid and argv[4] + "/" + fid + ".json" in files
        return {"exit": 0, "results": [{"id": fid, "verdict": "verified",
                                        "caught_by": [argv[2] + "::test_threshold"]}]}

    monkeypatch.setattr(sandbox, "run", runner)
    report = command(tmp_path, adapter(), "--tasks", taskdir)
    assert calls == ["intent", "verify"]
    assert report["verified"] == report["mutation_trials"] == 1
    assert report["exit"] == 0 and report["input_tokens"] == 15
    assert not list(tmp_path.rglob("*.py"))


def test_never_runs_drafts_locally(tmp_path, monkeypatch):
    from dyetb import sandbox
    def unavailable(*a, **k):
        raise sandbox.SandboxError("no runtime")

    monkeypatch.setattr(sandbox, "run", unavailable)
    sentinel = tmp_path / "should-not-exist"
    source = f"open({str(sentinel)!r},'w').close()\ndef test_threshold(): assert True"
    result = command(tmp_path, adapter(source))
    assert result["exit"] == 2 and result["status"] == "error"
    assert not sentinel.exists() and not list(tmp_path.rglob("*.py"))


def test_retry_invalid_source(tmp_path, monkeypatch):
    from dyetb import sandbox
    monkeypatch.setattr(sandbox, "run", lambda root, image, argv, timeout, files: evidence(files, argv))
    script = ("import sys,json\nif json.load(sys.stdin)['attempt']==1:\n    " + adapter("invalid") +
              "\nelse:\n    " + adapter())
    report = command(tmp_path, script, "--attempts", "2")
    assert report["attempts"] == 2 and report["exit"] == 0 and report["cost_usd"] == 0.2


@pytest.mark.parametrize("script,opts,exitcode", [
    ("print('{}')", ["--max-cost-usd", "1"], 2),
    (adapter(cost=-1), [], 2),
    (adapter(), ["--max-cost-usd", "0.05"], 3),
    (adapter(), ["--context", "shipping.py"], 2),
    ("import time; time.sleep(20)", ["--budget", "0.25s"], 3),
])
def test_failure_accounting(tmp_path, script, opts, exitcode):
    assert command(tmp_path, script, *opts)["exit"] == exitcode


def test_generator_can_abstain(tmp_path):
    result = command(tmp_path, "print('{\"requirements\":[]}')", "--attempts", "2")
    assert result["exit"] == 4 and result["attempts"] == 1
    assert result["abstained"] and not result["proposed"]
