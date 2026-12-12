"""Integration with a synthetic PR. No GitHub service needed."""
import json
import subprocess

from dyetb.cli import main
from dyetb.observe import measurement, selected


def test_sampling_and_error(tmp_path):
    key = "private/repo#22"
    assert not selected(key, 0) and selected(key, 100)
    assert sum(selected(key, i) for i in range(101)) in range(1, 101)
    for name, options, status, code in [
        ("skip", ["--sample", "0"], "sampled_out", 0),
        ("bad", ["--setup-failed"], "error", 2),
        ("no-git", [], "error", 2),
    ]:
        out = tmp_path / name
        args = ["observe", str(tmp_path), "--out", str(out), "--key", key, *options]
        assert main(args) == code
        saved = (out / "metrics.json").read_text()
        assert key not in saved and str(tmp_path) not in saved
        assert json.loads(saved)["status"] == status
        assert main(args) == 2
        assert (out / "metrics.json").read_text() == saved


def test_accounting():
    assert measurement({"exit": 0}, 0)["status"] == "nothing_judged"
    partial = {"exit": 1, "breaks": [{"status": "survived"}], "budget_ran_out": True}
    assert measurement(partial, 1)["status"] == "partial"
    assert measurement(partial, 0)["status"] == "error"
    assert measurement({"exit": 3}, 3)["budget_exhausted"]


def project(root):
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=dev", "-c", "user.email=dev@example.org",
                    "commit", "-qm", "base", "--allow-empty"], cwd=root, check=True)
    (root / "calc.py").write_text("def cost(n):\n    return n + 4\n")
    (root / "test_calc.py").write_text("from calc import cost\ndef test_cost():\n    assert cost(2) is not None\n")


def test_review_roundtrip(tmp_path):
    src, out = tmp_path / "source", tmp_path / "data"
    project(src)
    (src / "contract.py").write_text("from calc import cost\ndef test_total():\n    assert cost(2) == 5\n")
    (src / "requirements.json").write_text(json.dumps({"requirements": [
        {"id": "total", "expectation": "Add three", "test": "contract.py::test_total"}]}))
    assert main(["observe", str(src), "--key", "repo#4", "--base", "HEAD", "--no-fork",
                 "--out", str(out), "--intent", "requirements.json"]) == 0
    raw = (out / "metrics.json").read_text()
    assert all(s not in raw for s in ("calc", "test_total", "Add three", "cost", "repo#4", str(src)))
    record = json.loads(raw)
    assert record["intent"] == {"candidate": 1}
    assert record["judged"] == 1 and record["status"] == "complete"
    fid = record["findings"][0]["id"]
    assert main(["feedback", str(out), record["run_id"], fid, "useful", "--actor", "human"]) == 0
    assert main(["outcome", str(out), record["run_id"], "--regressions", "0"]) == 0
    assert main(["summary", str(out), "--json", str(out / "summary.json")]) == 0
    assert json.loads((out / "summary.json").read_text())["pending"] == []


def test_collection_crash(tmp_path):
    src, out = tmp_path / "source", tmp_path / "data"
    project(src)
    (src / "conftest.py").write_text("def pytest_collection_modifyitems(items):\n    raise RuntimeError('broken')\n")
    assert main(["observe", str(src), "--key", "repo#5", "--base", "HEAD", "--out", str(out)]) == 2
    assert json.loads((out / "report.json").read_text())["collection_failure"]["returncode"] == 3


def test_daily_download(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "examples" / "review.sh"
    # Stand in for gh and the installed console script, entirely offline.
    gh = tmp_path / "gh"
    gh.write_text("""#!/bin/bash
if [[ $2 == list ]]; then
    printf '101\\t1\\n'
else
    while [[ $1 != --dir ]]; do shift; done
    mkdir -p "$2"
    cp "$METRICS" "$2/metrics.json"
    echo downloaded >> "$COUNT"
fi
""")
    dyetb = tmp_path / "dyetb"
    dyetb.write_text('#!/bin/bash\nexec python -m dyetb "$@"\n')
    gh.chmod(0o700)
    dyetb.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("PYTHONPATH", str(script.parents[1] / "tool"))
    monkeypatch.setenv("COUNT", str(tmp_path / "count"))
    monkeypatch.setenv("METRICS", str(tmp_path / "source" / "metrics.json"))
    assert main(["observe", "--key", "repo#6", "--sample", "0", "--out", str(tmp_path / "source")]) == 0
    for _ in range(2):
        subprocess.run(["bash", str(script), str(tmp_path / "results")], cwd=tmp_path, check=True)
    assert (tmp_path / "count").read_text().splitlines() == ["downloaded"]
    assert json.loads((tmp_path / "results" / "summary.json").read_text())["prs"] == 1


def test_reason_codes():
    for data, code, reason in [
        ({"nothing_judged": "no changed Python lines outside tests"}, 4, "no_source_changes"),
        ({"setup_unfinished": {"phase": "the coverage map"}}, 3, "mapping_budget"),
        ({"short_circuit": True}, 4, "no_mutation_available"),
        ({"collection_failure": {"returncode": 3}}, 2, "collection_failed"),
        ({"parse_errors": [{}]}, 4, "parse_error"),
    ]:
        assert measurement(dict(data, exit=code), code)["reason"] == reason
    report = {"exit": 0, "breaks": [{"status": "caught", "how": "timeout"},
                                    {"status": "caught", "how": "fail"}]}
    row = measurement(report, 0)
    assert row["status"] == "partial"
    assert row["test_failures"] == row["non_test_catches"] == row["timeout_catches"] == 1


def test_local_revision_requires_clean_worktree(tmp_path, monkeypatch):
    from dyetb.observe import _clean_head
    repo = tmp_path / "source"
    project(repo)
    assert _clean_head(repo) is None
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=dev", "-c", "user.email=dev@example.org",
                    "commit", "-qm", "example"], cwd=repo, check=True)
    head = _clean_head(repo)
    assert head and len(head) >= 40
    out = repo / ".dyetb" / "data"
    monkeypatch.delenv("DYETB_PR_HEAD_SHA", raising=False)
    assert main(["observe", str(repo), "--base", "HEAD", "--key", "local", "--out", str(out)]) == 0
    assert json.loads((out / "report.json").read_text())["locator"]["head_sha"] == head
    assert head not in (out / "metrics.json").read_text()
    (repo / "calc.py").write_text("pass")
    assert _clean_head(repo) is None
