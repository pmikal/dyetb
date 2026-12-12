"""One synthetic history, observed at the time and retrospectively."""
import json
import subprocess

from dyetb.cli import main


def test_factory(tmp_path):
    project = tmp_path / "repo"
    project.mkdir()

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=example", "-c", "user.email=dev@example.org",
                                        *args], cwd=project, text=True).strip()

    def commit(description):
        git("add", ".")
        git("commit", "-qm", description)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    source = project / "pricing.py"
    source.write_text("def price(n):\n    return n + 3\n")
    (project / "test_price.py").write_text("from pricing import price\n\ndef test_smoke():\n    assert price(2) is not None\n")
    base = commit("Initial price")
    source.write_text("def price(n):\n    return n + 4\n")
    bad = commit("Update price (#42)")
    observed = tmp_path / "observations"
    assert main(["observe", str(project), "--key", "example#42", "--out", str(observed),
                 "--no-fork", "--base", base]) == 0
    assert json.loads((observed / "metrics.json").read_text())["survived"] == 1

    source.write_text("def price(n):\n    return n + 3\n")
    (project / "test_boundary.py").write_text("from pricing import price\n\ndef test_exact():\n    assert price(2) == 5\n")
    fix = commit("Fix incorrect price (#43)")
    replay = tmp_path / "replay"
    assert main(["replay", str(project), "--out", str(replay), "--trusted-local", "--budget", "90s"]) == 0
    assert json.loads((replay / "replay.json").read_text())["judged_commits"] == 2

    events = tmp_path / "events.json"
    events.write_text(json.dumps({"events": [{"confirmed": True, "id": "test-1", "fix": fix, "introduced": bad}]}))
    report = tmp_path / "attribution.json"
    assert main(["attribute", str(project), "--observations", str(observed), "--observations", str(replay),
                 "--events", str(events), "--replay-tests", "--trust-history", "--json", str(report)]) == 0
    totals = json.loads(report.read_text())["totals"]
    assert totals["confirmed_events"] == totals["distinguished"] == 1
    assert totals["observation_overlap_fixes"] == totals["replay_overlap_fixes"] == 1
    assert git("status", "--porcelain") == ""
    assert git("rev-parse", "HEAD") == fix
    assert main(["digest", str(tmp_path), "--json", str(tmp_path / "digest.json")]) == 0
    digest = json.loads((tmp_path / "digest.json").read_text())
    assert digest["totals"]["prs"] == 1
    assert digest["replay"][0]["judged_commits"] == 2
    assert digest["attribution"][0]["confirmed_events"] == 1
    assert bad not in json.dumps(digest)


def test_compare_missing_and_partial_pairs(tmp_path):
    for name, statuses in [("before", ["complete", "complete", "partial"]),
                           ("after", ["pending", "complete", "complete"])]:
        records = [dict(head_sha=str(i), base=str(i-1), status=s, judged=int(s != "pending"),
                        findings=int(name == "before")) for i, s in enumerate(statuses)]
        (tmp_path / name).write_text(json.dumps({"schema_version": 1, "records": records}))
    out = tmp_path / "paired.json"
    assert main(["compare", str(tmp_path / "before"), str(tmp_path / "after"), "--json", str(out)]) == 0
    assert json.loads(out.read_text())["pairs"] == {"partial_pair": 1, "lost_verdict": 1, "fewer_findings": 1}


def test_digest_hides_unknown_cost_and_rejects_stale_matrix(tmp_path):
    from dyetb.evidence import _digest
    data = dict(schema_version=1, run_id="a", status="complete", cost_usd=None,
                intent={"candidate": 1}, judgments={"uncertain": 1})
    (tmp_path / "intent-counts.json").write_text(json.dumps(data))
    row = _digest(tmp_path)["autonomous"]
    assert row["cost_usd"] is None and row["intent"]["candidate"] == 1
    for file, snapshot in (("suite.json", "old"), ("matrix.json", "new")):
        (tmp_path / file).write_text(json.dumps(dict(schema_version=1, snapshot=snapshot)))
    assert main(["digest", str(tmp_path)]) == 2
