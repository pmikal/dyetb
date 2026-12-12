"""Replays only ephemeral local Git repositories."""
import argparse
import json
import subprocess
from pathlib import Path

import pytest

from dyetb import replay, review


def invoke(*argv):
    ap = argparse.ArgumentParser()
    replay.add_parser(ap.add_subparsers())
    args = ap.parse_args(["replay", *map(str, argv)])
    return args.handler(args)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), "-c", "user.email=t@example.org",
                                    "-c", "user.name=Test", "-c", "commit.gpgsign=false",
                                    *args], text=True).strip()


def commit(repo):
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "change")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "calc.py").write_text("def add(x):\n    return x + 1\n")
    (root / "test_calc.py").write_text("from calc import add\ndef test_add(): assert add(2) is not None\n")
    base = commit(root)
    (root / "calc.py").write_text("def add(x):\n    return x + 4\n")
    head = commit(root)
    return root, base, head


def test_snapshot_is_independent(tmp_path, project):
    root, base, head = project
    (root / "calc.py").write_text("dirty")
    git(root, "remote", "add", "origin", "https://example.invalid/private")
    dest = tmp_path / "copy"
    replay.snapshot(root, head, dest, base=base)
    assert git(dest, "remote") == ""
    assert git(dest, "rev-parse", "HEAD") == head
    assert git(dest, "diff", "--name-only", base) == "calc.py"
    assert git(dest, "status", "--short") == ""
    assert (dest / "calc.py").read_text().endswith("x + 4\n")
    assert not (dest / ".git/objects/info/alternates").exists()
    assert (root / "calc.py").read_text() == "dirty"
    with pytest.raises(FileExistsError):
        replay.snapshot(root, base, dest)
    with pytest.raises(ValueError):
        replay.snapshot(root, "--help", tmp_path / "bad")


def test_local_change_and_resume(tmp_path, project):
    root, base, head = project
    (root / "calc.py").write_text("uncommitted")
    out = tmp_path / "data"
    assert invoke(root, "--out", out) == 0
    assert not (out / "runs").exists()
    assert json.loads((out / "replay.json").read_text())["remaining"] == 1
    assert invoke(root, "--out", out, "--trusted-local") == 0
    r = json.loads((out / "replay.json").read_text())
    assert r["judged_commits"] == r["findings"] == 1
    assert r["remaining"] == 0
    row = json.loads((out / "runs" / head / "report.json").read_text())
    assert row["locator"] == {"head_sha": head, "base": base}
    stats = review.summarize(review._load(out), out / "feedback.jsonl")
    assert stats["latest_by_group"]["replay"]["runs_with_findings"] == 1
    assert invoke(root, "--out", out, "--trusted-local") == 0
    assert json.loads((out / "replay.json").read_text())["reused"] == 1
    assert invoke(root, "--out", out, "--trusted-local", "--per-commit", "60s") == 2
    assert (root / "calc.py").read_text() == "uncommitted"
    assert git(root, "rev-parse", "HEAD") == head
    assert git(root, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_batch_and_failure(tmp_path, project, monkeypatch):
    root, _, head = project
    (root / "docs.md").write_text("readme")
    new = commit(root)
    out = tmp_path / "data"
    def fail(*args):
        raise RuntimeError("no image")
    monkeypatch.setattr(replay, "_check", fail)
    assert invoke(root, "--out", out, "--image", "fixture", "--limit", 1) == 2
    r = json.loads((out / "replay.json").read_text())
    assert r["attempted"] == 1 and r["remaining"] == 1
    assert r["records"][0]["head_sha"] == new
    assert r["statuses"] == {"error": 1, "pending": 1}
    assert invoke(root, "--out", out, "--image", "fixture", "--limit", 1) == 2
    r = json.loads((out / "replay.json").read_text())
    assert r["attempted"] == 2 and r["reused"] == 1
    assert r["records"][1]["head_sha"] == head
    assert invoke(root, "--out", out, "--since", "nonsense") == 2
    assert invoke(root, "--out", out, "--budget", "0") == 2


def test_symlinks_are_never_followed(tmp_path, project):
    root, _, _ = project
    (root / "external").symlink_to(tmp_path / "not-in-the-repo")
    link = commit(root)
    with pytest.raises(ValueError, match="symlinks"):
        replay.snapshot(root, link, tmp_path / "work")


def test_container_uses_private_git_and_records_timeout(tmp_path, project, monkeypatch):
    from dyetb import sandbox
    root, base, head = project
    out = tmp_path / "out"

    def run(repo, image, args, timeout, *, include_git):
        assert image == "local-image" and include_git and timeout <= 20
        assert git(repo, "rev-parse", "HEAD") == head
        assert args[args.index("--base") + 1] == base
        raise sandbox.SandboxTimeout("deadline")

    monkeypatch.setattr(sandbox, "run", run)
    assert invoke(root, "--image", "local-image", "--per-commit", "20s", "--out", out) == 2
    metrics = json.loads((out / "runs" / head / "metrics.json").read_text())
    assert metrics["reason"] == "check_timeout" and metrics["budget_exhausted"]
    assert str(root) not in json.dumps(metrics)
