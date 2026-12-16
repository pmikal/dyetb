"""Offline review of observation artifacts. No source, GitHub client or model required."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys

from .observe import LINE_COUNTS, TIMINGS

INTENT = ("passed", "candidate", "inconsistent", "error", "budget", "skipped")
VOTES = ("useful", "not-useful")
ACTIONS = ("verified", "merged", "removed")
MEASURES = ("regressions", "cost_usd", "unnecessary_tests")


def add_parser(sub):
    for cmd, description in (
        ("summary", "review observation artifacts and rank findings by human feedback"),
        ("feedback", "record a finding decision or repair event locally"),
        ("outcome", "record observed PR totals locally, including explicit zeroes"),
    ):
        p = sub.add_parser(cmd, help=description)
        p.set_defaults(handler=run)
        p.add_argument("directory", type=Path, help="directory containing downloaded metrics.json files")
        if cmd == "summary":
            p.add_argument("--json", type=Path, help="write the full summary, including every pending finding")
            p.add_argument("--details", action="store_true", help="print local report locations and descriptions (private)")
            p.add_argument("--limit", type=int, default=10, help="maximum findings to print (default 10)")
        else:
            p.add_argument("run_id")
            if cmd == "feedback":
                p.add_argument("finding_id")
                p.add_argument("event", choices=VOTES + ACTIONS)
                p.add_argument("--actor", required=True, choices=["human", "agent", "ci"])
                p.add_argument("--reason", default="", help="kept only in the local journal")
            else:
                p.add_argument("--regressions", type=int)
                p.add_argument("--cost-usd", type=float)
                p.add_argument("--unnecessary-tests", type=int)


def _day_order(row):
    return datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).astimezone(timezone.utc)


def _load(directory, details=None):
    runs = {}
    for path in sorted(directory.rglob("metrics.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row.get("schema_version") != 1:
            raise ValueError(f"{path} has an unsupported metrics schema")
        key = row["run_id"]
        if key in runs and runs[key] != row:
            raise ValueError(f"conflicting metrics for run {key}")
        runs[key] = row
        if details is not None:
            parent = path.parent
            candidates = [parent / "report.json"]
            if parent.name.endswith("-metrics"):
                candidates.append(parent.with_name(parent.name.removesuffix("-metrics") + "-details") / "report.json")
            for candidate in candidates:
                if candidate.is_file() and not candidate.is_symlink() and not candidate.parent.is_symlink():
                    details[key] = candidate
                    break
    if not runs:
        raise ValueError(f"no metrics.json found under {directory}")
    return runs


def _record(args, runs, journal):
    row = runs[args.run_id]
    entry = dict(schema_version=1, run_id=args.run_id, pr_id=row["pr_id"],
                 timestamp=datetime.now(timezone.utc).isoformat())
    if args.cmd == "feedback":
        finding = next((f for f in row["findings"] if f["id"] == args.finding_id), None)
        if finding is None:
            raise ValueError("finding does not belong to this run")
        entry.update(finding_id=args.finding_id, operator=finding["operator"], project_id=row.get("project_id"),
                     actor=args.actor, event=args.event, reason=args.reason)
    else:
        values = {k: getattr(args, k) for k in MEASURES if getattr(args, k) is not None}
        if not values or any(v < 0 or not math.isfinite(v) for v in values.values()):
            raise ValueError("provide at least one finite, non-negative PR total")
        entry.update(event="outcome", values=values)
    with journal.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    print(f"Recorded {entry['event']} for {args.run_id} in {journal}")


def _history(journal):
    # A rerun of the same PR must not multiply a vote, action or outcome.
    votes, actions, outcomes = {}, set(), defaultdict(dict)
    if journal.exists():
        with journal.open(encoding="utf-8") as fh:
            for line in fh:
                entry = json.loads(line)
                if entry["schema_version"] != 1:
                    raise ValueError("unsupported feedback schema")
                pr, event = entry["pr_id"], entry["event"]
                if event == "outcome":
                    outcomes[pr].update(entry["values"])
                    continue
                key = (pr, entry.get("project_id"), entry["finding_id"])
                if event in VOTES:
                    votes[key, entry["actor"]] = (entry["operator"], event)
                elif event in ACTIONS:
                    actions.add((key, event))
                else:
                    raise ValueError(f"unknown feedback event {event}")
    return votes, actions, outcomes


def _latency(values):
    # Nearest-rank percentiles. Omit missing observations rather than imputing zero.
    times = sorted(v for v in values if v is not None)
    if any(v < 0 or not math.isfinite(v) for v in times):
        raise ValueError("invalid elapsed time")
    return dict(n=len(times), total_s=round(sum(times), 3) if times else None,
                p50_s=times[math.ceil(0.50 * len(times)) - 1] if times else None,
                p95_s=times[math.ceil(0.95 * len(times)) - 1] if times else None)


def _totals(rows):
    selected = [r for r in rows if r["status"] != "sampled_out"]
    checks = [r["intent"] for r in rows if "intent" in r]
    findings = [f for r in rows for f in r["findings"]]
    lines = {k: sum(r.get("lines", {}).get(k, 0) for r in rows) for k in LINE_COUNTS}
    caches = [r["cache"] for r in selected if r.get("cache")]
    reasons_by_status = {}
    for status in ("nothing_judged", "partial", "error"):
        reasons_by_status[status] = dict(Counter(r.get("reason") or "unknown" for r in rows if r["status"] == status))
    latencies = {k: _latency(r.get(k) for r in selected)
                 for k in ("wall_s", "setup_s", "action_s", "intent_wall_s")}
    timings = {k: _latency(r.get("timing", {}).get(k) for r in selected) for k in TIMINGS}
    errors = Counter(r.get("error_phase") or "unknown" for r in rows if r["status"] == "error")
    return dict(
        runs=len(rows), prs=len({r["pr_id"] for r in rows}), selected_runs=len(selected),
        fork_fallbacks=sum(bool(r.get("fork_dropped")) for r in rows),
        judged_runs=sum(r["judged"] > 0 for r in rows), runs_with_findings=sum(bool(r["findings"]) for r in rows),
        statuses=dict(Counter(r["status"] for r in rows)), error_phases=dict(errors),
        reasons_by_status=reasons_by_status, budget_exhausted=sum(r["budget_exhausted"] for r in rows),
        selected_prs=len({r["pr_id"] for r in selected}),
        judged_prs=len({r["pr_id"] for r in rows if r["judged"] > 0}),
        prs_with_findings=len({r["pr_id"] for r in rows if r["findings"]}),
        prs_budget_exhausted=len({r["pr_id"] for r in rows if r["budget_exhausted"]}),
        intent_runs=len(checks), intent={k: sum(c.get(k, 0) for c in checks) for k in INTENT},
        findings=len(findings), findings_by_operator=dict(Counter(f["operator"] for f in findings)),
        # metrics written before the label was recorded have no "certain": counted as certain
        findings_certain=sum(1 for f in findings if f.get("certain", True)),
        findings_not_certain=sum(1 for f in findings if not f.get("certain", True)),
        lines=lines, unjudged_lines=sum(n for k, n in lines.items() if k not in ("reached", "filtered", "nothing_to_break")),
        unjudged_breaks=sum(r["tried"] - r["judged"] for r in rows),
        cache=dict(runs=len(caches), warm=sum(bool(c.get("warm")) for c in caches),
                   restored=sum(bool(c.get("restored")) for c in caches),
                   hits=sum(c.get("hits", 0) for c in caches), misses=sum(c.get("misses", 0) for c in caches)),
        wall_p50_s=latencies["wall_s"]["p50_s"], wall_p95_s=latencies["wall_s"]["p95_s"],
        elapsed=latencies, timing={k: stats for k, stats in timings.items() if stats["n"]},
        **{k: sum(r.get(k) or 0 for r in rows) for k in (
            "tried", "judged", "caught", "survived", "unstable", "hidden", "over_cap",
            "non_test_catches", "test_failures", "timeout_catches", "mapped_tests", "screened_tests",
            "parse_errors", "collection_errors", "uncollected_files", "breaks_not_tried", "unmeasured_files")},
    )


def _latest(rows):
    # A retry of an older workflow can finish after a newer PR revision.
    # Within one workflow, retries may rerun only a subset of its projects.
    ci = [r for r in rows if r.get("ci_run_id") is not None]
    local = [r for r in rows if r.get("ci_run_id") is None]
    current = {}
    if ci:
        newest = max(int(r["ci_run_id"]) for r in ci)
        for row in sorted(ci, key=lambda r: (int(r.get("ci_attempt", 1)), _day_order(r), r["run_id"])):
            if int(row["ci_run_id"]) == newest:
                current[row.get("project_id")] = row
    if local:
        last = max(local, key=lambda r: (_day_order(r), r["run_id"]))
        if not current or _day_order(last) > max(map(_day_order, current.values())):
            return [last]
    return list(current.values())


def summarize(runs, journal):
    votes, actions, outcomes = _history(journal)
    by_day, by_group, by_pr = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in sorted(runs.values(), key=_day_order):
        by_day[_day_order(row).date().isoformat()].append(row)
        by_pr[row["pr_id"]].append(row)
    latest = {pr: _latest(rows) for pr, rows in by_pr.items()}
    active = [r for batch in latest.values() for r in batch]
    for pr, batch in latest.items():
        if len({r["group"] for r in batch}) != 1:
            raise ValueError(f"conflicting groups for PR {pr}")
        by_group[batch[0]["group"]].extend(batch)
    groups = {}
    for group, rows in by_group.items():
        stats = _totals(rows)
        stats["outcomes"] = {}
        for metric in MEASURES:
            values = [outcomes[pr][metric] for pr in sorted({r["pr_id"] for r in rows}) if metric in outcomes[pr]]
            stats["outcomes"][metric] = dict(
                prs=len(values), total=sum(values) if values else None,
                per_observed_pr=sum(values) / len(values) if values else None)
        groups[group] = stats

    history, actors = defaultdict(Counter), defaultdict(Counter)
    for (_, actor), (operator, vote) in votes.items():
        actors[actor][vote] += 1
        if actor == "human":
            history[operator][vote] += 1
    pending = []
    for row in active:
        pr = row["pr_id"]
        for finding in row["findings"]:
            key = (pr, row.get("project_id"), finding["id"])
            if (key, "human") in votes or (key, "merged") in actions:
                continue
            operator = finding["operator"]
            counts = history[operator]
            # One positive and one negative prior vote keep unseen operators neutral.
            score = (counts["useful"] + 1) / (sum(counts.values()) + 2)
            pending.append(dict(run_id=row["run_id"], finding_id=finding["id"], status=finding["status"],
                                operator=operator, human_votes=sum(counts.values()), priority=round(score, 6)))
    pending.sort(key=lambda f: (-f["priority"], f["run_id"], f["finding_id"]))
    return dict(schema_version=1, totals=_totals(runs.values()), latest_totals=_totals(active), prs=len(latest),
                latest_runs={pr: [r["run_id"] for r in batch] for pr, batch in latest.items()},
                daily={day: _totals(rows) for day, rows in by_day.items()}, latest_by_group=groups,
                votes_by_actor=dict(actors), repair_events=dict(Counter(event for _, event in actions)),
                pending=pending)


def _show(report, limit, details):
    totals, latest = report["totals"], report["latest_totals"]
    print(f"Runs  {totals['runs']} total  {totals['selected_runs']} selected  "
          f"{totals['judged_runs']} with judgments  {totals['runs_with_findings']} with findings  "
          f"{totals['budget_exhausted']} exhausted budget")
    print(f"PRs (latest)  {latest['prs']} total  {latest['selected_prs']} selected  "
          f"{latest['judged_prs']} with judgments  {latest['prs_with_findings']} with findings  "
          f"{latest['prs_budget_exhausted']} exhausted budget")
    stats = report["totals"]
    print(f"Findings  {stats['findings']} total  {stats['findings_certain']} certain  "
          f"{stats['findings_not_certain']} not certain (checked against part of the tests)")
    print(f"Breaks  {stats['caught']} caught  {stats['survived']} survived  {stats['unstable']} unstable  "
          f"{stats['unjudged_breaks']} unjudged  {stats['breaks_not_tried']} not tried")
    if stats["non_test_catches"]:
        print(f"  {stats['non_test_catches']} catches without a failing test, including {stats['timeout_catches']} timeouts")
    print("Unjudged lines", stats["unjudged_lines"], "Cache", stats["cache"],
          "Findings by operator", stats["findings_by_operator"])
    for kind, elapsed in stats["elapsed"].items():
        if elapsed["n"]:
            print(f"{kind}  p50 {elapsed['p50_s']}  p95 {elapsed['p95_s']}  n={elapsed['n']}")
    for day, row in report["daily"].items():
        print(f"{day} UTC  {row['statuses']}  {row['judged']}/{row['tried']} judged  "
              f"{row['findings']} findings ({row['findings_not_certain']} not certain)  {row['budget_exhausted']} exhausted budget")
        for status, reasons in row["reasons_by_status"].items():
            if reasons:
                print(" ", status, reasons)
        if row["intent_runs"]:
            print("  Intent checks", row["intent"], "across", row["intent_runs"], "runs")
    for group, stats in report["latest_by_group"].items():
        print(f"{group} ({stats['prs']} PRs, {stats['runs']} latest project runs)  {stats['statuses']}")
        for k, v in stats["outcomes"].items():
            rate = f"{v['per_observed_pr']:.6g}" if v["prs"] else "unknown"
            print(f"  {k} per observed PR {rate} ({v['prs']}/{stats['prs']} observed)")
    print("Votes", json.dumps(report["votes_by_actor"]), "Repair events", report["repair_events"])
    print(f"Pending review ({len(report['pending'])} total)  run_id finding_id operator status priority human_votes")
    loaded = {}
    for f in report["pending"][:limit]:
        print(f["run_id"], f["finding_id"], f["operator"], f["status"], f["priority"], f["human_votes"])
        if details is None:
            continue
        path = details.get(f["run_id"])
        if path and path not in loaded:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("run_id", f["run_id"]) != f["run_id"]:
                raise ValueError(f"{path} does not match the metrics run")
            loaded[path] = data.get("locator", {}), {item["id"]: item for item in data.get("findings", [])}
        locator, items = loaded.get(path, ({}, {}))
        item = items.get(f["finding_id"])
        if item:
            # Escape terminal control characters from the checked repository.
            pr = f"PR #{locator['pr_number']}  " if locator.get("pr_number") else ""
            print("  ", json.dumps(str(path)), json.dumps(f"{pr}{item['file']}:{item['line']}  {item['description']}"))
        else:
            print("   No matching local report detail")


def run(args):
    try:
        details = {} if args.cmd == "summary" and args.details else None
        runs = _load(args.directory, details)
        journal = args.directory / "feedback.jsonl"
        if args.cmd == "summary":
            if args.limit < 0:
                raise ValueError("--limit must be non-negative")
            report = summarize(runs, journal)
            if args.json:
                if args.json.name in ("metrics.json", "feedback.jsonl", "report.json"):
                    raise ValueError("choose a summary output separate from the input files")
                args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            _show(report, args.limit, details)
        else:
            _record(args, runs, journal)
        return 0
    except (OSError, KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        print(f"dyetb {args.cmd} could not use observation data: {exc}", file=sys.stderr)
        return 2
