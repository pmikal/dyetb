"""Review synthetic observation runs without needing a Git checkout."""
import argparse
import json

from dyetb import review


def invoke(*args):
    parser = argparse.ArgumentParser()
    review.add_parser(parser.add_subparsers(dest="cmd"))
    parsed = parser.parse_args(list(map(str, args)))
    return parsed.handler(parsed)


def artifact(directory, run, pr, day, findings=(), status="complete", group="observation"):
    directory.mkdir()
    data = dict(schema_version=1, run_id=run, pr_id=pr, timestamp=f"2026-03-{day:02d}T00:00:00Z",
                status=status, group=group, wall_s=0 if status == "sampled_out" else 10,
                budget_exhausted=status == "partial", judged=len(findings), tried=len(findings),
                caught=0, survived=len(findings), unstable=0,
                findings=[dict(id=f, operator=op, status="survived") for f, op in findings])
    (directory / "metrics.json").write_text(json.dumps(data))


def summary(directory):
    path = directory / "summary.json"
    assert invoke("summary", directory, "--json", path) == 0
    return json.loads(path.read_text())


def test_rollup(tmp_path):
    artifact(tmp_path / "r1", "first", "pr1", 1, [("old", "A")], "partial")
    artifact(tmp_path / "duplicate", "first", "pr1", 1, [("old", "A")], "partial")
    artifact(tmp_path / "r2", "latest", "pr1", 2, [("new", "A")])
    artifact(tmp_path / "r3", "third", "pr2", 2, status="error")
    artifact(tmp_path / "r4", "fourth", "pr3", 3, status="sampled_out")
    report = summary(tmp_path)
    assert report["totals"]["runs"] == 4
    assert report["prs"] == 3
    assert report["totals"]["budget_exhausted"] == 1
    assert report["totals"]["statuses"]["error"] == 1
    assert report["daily"]["2026-03-03"]["wall_p95_s"] is None
    assert [f["finding_id"] for f in report["pending"]] == ["new"]


def test_rank_only_learns_from_human_votes(tmp_path):
    artifact(tmp_path / "r1", "a", "pr1", 1, [("a1", "A"), ("b1", "B")])
    artifact(tmp_path / "r2", "b", "pr2", 2, [("a2", "A"), ("b2", "B")])
    assert invoke("feedback", tmp_path, "a", "a2", "useful", "--actor", "agent") == 2
    assert invoke("feedback", tmp_path, "a", "a1", "not-useful", "--actor", "agent") == 0
    assert all(f["priority"] == 0.5 for f in summary(tmp_path)["pending"])
    for vote in ["not-useful", "useful", "useful"]:
        assert invoke("feedback", tmp_path, "a", "a1", vote, "--actor", "human", "--reason", "private") == 0
    for event in ["verified", "merged", "merged", "removed"]:
        assert invoke("feedback", tmp_path, "a", "b1", event, "--actor", "ci") == 0
    report = summary(tmp_path)
    assert report["votes_by_actor"] == {"agent": {"not-useful": 1}, "human": {"useful": 1}}
    assert report["repair_events"] == {"verified": 1, "merged": 1, "removed": 1}
    assert [f["finding_id"] for f in report["pending"]] == ["a2", "b2"]
    assert report["pending"][0]["priority"] == 0.666667
    assert "private" not in json.dumps(report)


def test_outcome_totals_preserve_unknowns_and_deduplicate_revisions(tmp_path):
    artifact(tmp_path / "r1", "a", "pr1", 1, group="C")
    artifact(tmp_path / "r2", "b", "pr1", 2, group="C")
    artifact(tmp_path / "r3", "c", "pr2", 2, group="D")
    for args in [[], ["--cost-usd", "nan"], ["--regressions", "-1"]]:
        assert invoke("outcome", tmp_path, "b", *args) == 2
    assert invoke("outcome", tmp_path, "a", "--regressions", 0, "--cost-usd", 3.5) == 0
    assert invoke("outcome", tmp_path, "b", "--cost-usd", 5) == 0
    groups = summary(tmp_path)["latest_by_group"]
    assert groups["C"]["outcomes"]["regressions"] == {"prs": 1, "total": 0, "per_observed_pr": 0}
    assert groups["C"]["outcomes"]["cost_usd"] == {"prs": 1, "total": 5, "per_observed_pr": 5}
    assert groups["D"]["outcomes"]["regressions"] == {"prs": 0, "total": None, "per_observed_pr": None}


def test_incomplete_or_conflicting_input_is_visible(tmp_path):
    assert invoke("summary", tmp_path) == 2
    artifact(tmp_path / "r1", "a", "pr1", 1)
    artifact(tmp_path / "r2", "a", "pr2", 2)
    assert invoke("summary", tmp_path) == 2
    (tmp_path / "r2" / "metrics.json").write_text("{}")
    assert invoke("summary", tmp_path) == 2


def test_intent_totals_and_details_are_opt_in(tmp_path, capsys):
    for directory, detail_dir, run, count in (("local", "local", "local", 1),
                                             ("gh-metrics", "gh-details", "gh", 2)):
        artifact(tmp_path / directory, run, run, 1, [("abc", "A")])
        path = tmp_path / directory / "metrics.json"
        row = json.loads(path.read_text())
        row["intent"] = {"passed": count, "candidate": 1}
        path.write_text(json.dumps(row))
        (tmp_path / detail_dir).mkdir(exist_ok=True)
        detail = {"id": "abc", "file": f"private-{run}.py", "line": 7, "description": "change\nvalue"}
        (tmp_path / detail_dir / "report.json").write_text(json.dumps({"findings": [detail]}))
    artifact(tmp_path / "unknown", "none", "none", 2, [("xyz", "A")])
    report = summary(tmp_path)
    assert "private" not in capsys.readouterr().out
    assert report["totals"]["intent_runs"] == 2
    assert report["daily"]["2026-03-01"]["intent"]["passed"] == 3
    assert report["daily"]["2026-03-02"]["intent_runs"] == 0
    assert report["latest_by_group"]["observation"]["intent"]["candidate"] == 2
    assert invoke("summary", tmp_path, "--details", "--json", tmp_path / "with-details.json") == 0
    output = capsys.readouterr().out
    assert "private-local.py:7" in output and "private-gh.py:7" in output
    assert "change\\nvalue" in output and "No matching local report detail" in output
    assert report == json.loads((tmp_path / "with-details.json").read_text())
    assert "private" not in json.dumps(report)


def update(directory, **fields):
    path = directory / "metrics.json"
    values = json.loads(path.read_text())
    values.update(fields)
    path.write_text(json.dumps(values))


def test_measurement_denominators_times_and_reasons(tmp_path):
    artifact(tmp_path / "r1", "a", "pr1", 1, [("f", "SBR")], "partial")
    update(tmp_path / "r1", setup_s=1, action_s=11, reason="budget", tried=4, judged=3,
           caught=1, unstable=1, non_test_catches=1, timeout_catches=1, breaks_not_tried=2, timing={"setup_s": 0.8, "coverage_map_s": 0.5},
           lines={"filtered": 2, "unreached": 1, "not_judged_unreliable": 2, "not_tried_budget": 2},
           cache={"hits": 9, "misses": 1, "restored": True, "warm": False})
    artifact(tmp_path / "r2", "b", "pr1", 2, status="nothing_judged")
    update(tmp_path / "r2", wall_s=20, reason="no_code", action_s=23, setup_s=3)
    artifact(tmp_path / "r3", "c", "pr2", 3, status="sampled_out")
    artifact(tmp_path / "r4", "d", "pr3", 3, status="error")
    update(tmp_path / "r4", wall_s=0, reason="setup", error_phase="setup", cache={"restored": False})
    report = summary(tmp_path)
    stats = report["totals"]
    assert stats["selected_runs"] == 3 and stats["selected_prs"] == 2
    assert stats["prs_with_findings"] == 1 and report["latest_totals"]["prs_with_findings"] == 0
    assert stats["wall_p50_s"] == 10 and stats["wall_p95_s"] == 20
    assert stats["elapsed"]["setup_s"]["n"] == 2 and stats["elapsed"]["action_s"]["p95_s"] == 23
    assert stats["timing"]["setup_s"]["p50_s"] == 0.8
    assert stats["reasons_by_status"] == {"nothing_judged": {"no_code": 1}, "partial": {"budget": 1},
                                         "error": {"setup": 1}}
    assert stats["unjudged_lines"] == 5 and stats["unjudged_breaks"] == 1
    assert stats["findings_by_operator"] == {"SBR": 1}
    assert stats["cache"] == {"runs": 2, "restored": 1, "warm": 0, "hits": 9, "misses": 1}
    assert stats["caught"] == stats["survived"] == stats["unstable"] == 1
    assert stats["breaks_not_tried"] == 2
    assert stats["non_test_catches"] == stats["timeout_catches"] == 1


def test_latest_workflow_retry_and_per_pr_outcomes(tmp_path):
    for run, day, workflow, attempt, project in [
        ("v1", 1, 9, 1, "api"), ("v2", 2, 10, 1, "api"), ("v2other", 2, 10, 1, "core"),
        ("v2retry", 3, 10, 2, "api"), ("v1retry", 4, 9, 2, "api")
    ]:
        artifact(tmp_path / run, run, "pr1", day, [(run, "SBR")])
        update(tmp_path / run, ci_run_id=workflow, ci_attempt=attempt, project_id=project)
    artifact(tmp_path / "r2", "b", "pr2", 2)
    artifact(tmp_path / "r3", "c", "pr3", 3)
    assert invoke("outcome", tmp_path, "v2retry", "--regressions", 2) == 0
    assert invoke("outcome", tmp_path, "b", "--regressions", 1) == 0
    report = summary(tmp_path)
    assert set(report["latest_runs"]["pr1"]) == {"v2other", "v2retry"}
    assert {f["finding_id"] for f in report["pending"]} == {"v2other", "v2retry"}
    group = report["latest_by_group"]["observation"]
    assert group["runs"] == 4 and group["prs"] == 3
    assert group["outcomes"]["regressions"] == {"prs": 2, "total": 3, "per_observed_pr": 1.5}


def test_project_feedback_does_not_hide_another_projects_finding(tmp_path):
    for project in ("api", "core"):
        artifact(tmp_path / project, project, "pr", 1, [("abc", "SBR")])
        update(tmp_path / project, ci_run_id=99, ci_attempt=1, project_id=project)
    assert invoke("feedback", tmp_path, "api", "abc", "useful", "--actor", "human") == 0
    report = summary(tmp_path)
    assert [f["run_id"] for f in report["pending"]] == ["core"]


def test_findings_certain_and_not_certain(tmp_path):
    artifact(tmp_path / "r1", "a", "pr1", 1, [("f1", "SBR"), ("f2", "AOR"), ("f3", "ROR")])
    data = json.loads((tmp_path / "r1" / "metrics.json").read_text())
    data["findings"][1]["certain"] = False      # a "not certain" finding (checked against part of the map)
    data["findings"][1]["unmapped_test_files"] = 3
    data["findings"][2]["certain"] = True
    (tmp_path / "r1" / "metrics.json").write_text(json.dumps(data))
    stats = summary(tmp_path)["totals"]
    # f1 has no "certain" (metrics from before it was recorded): counted as certain
    assert stats["findings"] == 3 and stats["findings_certain"] == 2 and stats["findings_not_certain"] == 1
