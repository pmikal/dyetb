"""Git fixtures with no external repositories or model calls."""
import argparse
import json
import subprocess
from pathlib import Path

import pytest

from dyetb import attribution


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), "-c", "user.name=Tester",
                                    "-c", "user.email=tests@example.org", "-c", "commit.gpgsign=false",
                                    *args], text=True).strip()


def commit(root, subject):
    git(root, "add", ".")
    git(root, "commit", "-qm", subject)
    return git(root, "rev-parse", "HEAD")


def invoke(root, *args):
    parser = argparse.ArgumentParser()
    attribution.add_parser(parser.add_subparsers())
    a = parser.parse_args(["attribute", str(root), *map(str, args)])
    return a.handler(a)


@pytest.fixture()
def history(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    source = root / "shipping.py"
    source.write_text("def free(n):\n    return n > 100\n")
    introduced = commit(root, "Shipping threshold (#231)")
    source.write_text("# offset\ndef free(n):\n    return n > 100\n")
    commit(root, "Document behavior")
    source.write_text("# offset\ndef free(n):\n    return n >= 100\n")
    (root / "test_shipping.py").write_text("from shipping import free\ndef test_exact():\n    assert free(100)\n")
    fix = commit(root, "Fix threshold, incident INC-123")
    source.write_text("local edits must survive\n")
    return root, introduced, fix


def test_blame_and_overlap(history, tmp_path):
    root, origin, fix = history
    for name, head, group, line in [("pr", "f"*40, "observation", 2), ("past", origin, "replay", 2),
                                    ("mismatch", "d"*40, "observation", 3)]:
        path = tmp_path / "runs" / name
        path.mkdir(parents=True)
        (path / "report.json").write_text(json.dumps({
            "locator": {"head_sha": head, "pr_number": 231}, "run_id": name,
            "findings": [{"id": name, "status": "survived", "file": "shipping.py", "line": line},
                         {"id": "skipped", "status": "unstable", "file": "shipping.py", "line": 2}]}))
        (path / "metrics.json").write_text(json.dumps({"group": group, "run_id": name}))
    dest = tmp_path / "attribution.json"
    assert invoke(root, "--observations", tmp_path/"runs", "--json", dest) == 0
    data = json.loads(dest.read_text())
    assert data["totals"]["confirmed_events"] == 0
    assert data["totals"]["observation_overlap_fixes"] == data["totals"]["replay_overlap_fixes"] == 1
    assert data["fixes"][0]["fix"] == fix
    assert set(data["fixes"][0]["signals"]) == {"fix", "incident"}
    item, = data["fixes"][0]["origins"]
    assert item["commit"] == origin and item["confidence"] == "low"
    links = {link["run_id"]: link for link in item["links"]}
    assert links["past"]["linked_by"] == "commit"
    assert links["pr"]["linked_by"] == "pr_number"
    assert links["mismatch"]["finding_ids"] == []
    assert links["past"]["finding_ids"] == ["past"]
    assert "INC-123" not in dest.read_text()


def test_explicit_events(history, tmp_path):
    root, origin, fix = history
    path = tmp_path / "events.json"
    out = tmp_path / "private.json"
    row = dict(id="incident-1", fix=fix, introduced=origin, confirmed=True)
    path.write_text(json.dumps({"events": [row]}))
    assert invoke(root, "--events", path, "--json", out) == 0
    data = json.loads(out.read_text())
    assert data["totals"]["confirmed_events"] == 1
    assert data["fixes"][0]["origins"][0]["confidence"] == "confirmed"
    path.write_text(json.dumps({"events": [row, row]}))
    assert invoke(root, "--events", path) == 2
    path.write_text(json.dumps({"events": [dict(row, introduced=fix)]}))
    assert invoke(root, "--events", path) == 2


def test_revert_and_additions(history, tmp_path):
    root, origin, fix = history
    (root / "shipping.py").write_text("# offset\ndef free(n):\n    return n > 100\n")
    commit(root, "Revert threshold\n\nThis reverts commit " + fix + ".")
    (root / "new.py").write_text("value = 1\n")
    commit(root, "Bugfix by addition")
    out = tmp_path / "private.json"
    assert invoke(root, "--json", out) == 0
    data = json.loads(out.read_text())
    assert data["fixes"][0]["status"] == "no_origin"
    assert data["fixes"][1]["origins"][0]["confidence"] == "medium"
    assert data["totals"]["confirmed_events"] == 0


def test_corrective_replay(history, tmp_path):
    root, _, fix = history
    out = tmp_path / "private.json"
    assert invoke(root, "--replay-tests") == 2
    assert invoke(root, "--replay-tests", "--trust-history", "--json", out) == 0
    data = json.loads(out.read_text())
    assert data["fixes"][0]["replay"]["status"] == "distinguished"
    assert data["totals"]["distinguished"] == 1
    assert data["totals"]["confirmed_events"] == 0
    assert git(root, "rev-parse", "HEAD") == fix
    assert (root / "shipping.py").read_text() == "local edits must survive\n"


def test_invalid_window_and_shallow(history, tmp_path):
    root, _, _ = history
    assert invoke(root, "--since", "0d") == 2
    clone = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", root.as_uri(), str(clone))
    out = tmp_path / "private.json"
    assert invoke(clone, "--json", out) == 3
    assert json.loads(out.read_text())["shallow"]


def test_unresolved_event_and_budget(history, tmp_path):
    root, _, _ = history
    events = tmp_path / "events.json"
    out = tmp_path / "private.json"
    events.write_text(json.dumps({"events": [dict(id="external", fix="d"*40, confirmed=True)]}))
    assert invoke(root, "--events", events, "--json", events) == 2
    assert invoke(root, "--events", events, "--json", out) == 3
    assert json.loads(out.read_text())["events_outside_history"] == 1
    assert invoke(root, "--budget", "0.00000001s", "--json", out) == 3
    assert json.loads(out.read_text())["budget_exhausted"]
