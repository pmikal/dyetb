"""Sparse, per-snapshot evidence of which pytest nodes detected which mutations."""
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

CLASSES = ("unique", "redundant", "weak", "flaky", "unknown")


def build_matrix(report, *, durations=None, expensive_s=1.0, complete=None, flaky=None):
    """Build from one snapshot. The audit runner owns scope and revision validation."""
    if not math.isfinite(expensive_s) or expensive_s < 0:
        raise ValueError("the expensive threshold must be a nonnegative finite duration")
    if complete is None:
        complete = report.get("matrix_complete") is True
    complete = bool(complete and report.get("all_tests", True) and not report.get("budget_ran_out")
                    and not report.get("parse_errors") and not report.get("collection_failure")
                    and report.get("exit") not in (2, 3, 4))
    times = report.get("test_durations", {}) if durations is None else durations
    if report.get("budget", {}).get("breaks_not_tried") or report.get("inconclusive"):
        complete = False
    unstable = set(flaky or ()) | set(report.get("line4", {}).get("changed_in_three_runs", {}))
    excluded = set(report.get("set_aside", {})) | set(report.get("line4", {}).get("set_aside", {}))
    failed_baseline = set(report.get("map", {}).get("not_passing_clean", ()))
    # An initial clean pass followed by a failed screen differs from a
    # consistently broken baseline. A skip or infrastructure issue is unknown.
    for node, reason in report.get("set_aside", {}).items():
        if (node in times and node not in failed_baseline and isinstance(reason, str)
                and reason.endswith((": failed", ": error"))):
            unstable.add(node)
    excluded.update(failed_baseline)
    excluded.update(unstable)
    if excluded:
        complete = False
    nodes = set(report.get("judges_screened", ())) | set(times) | excluded
    catches, passed, unclear, repeated = (defaultdict(set) for _ in range(4))
    owners, confirmed = defaultdict(set), defaultdict(set)
    mutations = {}
    for item in report["breaks"]:
        mid, status = item["id"], item["status"]
        if mid in mutations:
            raise ValueError(f"duplicate mutation id {mid!r} in a single snapshot")
        mutations[mid] = {k: item[k] for k in ("file", "line", "operator", "status") if k in item}
        trusted = status == "survived" or (status == "caught" and item.get("how", "fail") == "fail")
        verified = set(item.get("confirmed_catches", ()))
        if not trusted:
            complete = False
        for test, outcome in item.get("results", {}).items():
            nodes.add(test)
            if test in excluded or not trusted:
                unclear[test].add(mid)
            elif outcome == "failed" and status == "caught":
                owners[mid].add(test)
                catches[test].add(mid)
                if test in verified:
                    confirmed[mid].add(test)
                    repeated[test].add(mid)
            elif outcome == "passed":
                passed[test].add(mid)
            else:
                unclear[test].add(mid)
                complete = False
        if status == "caught" and not confirmed[mid]:
            complete = False
    if not mutations:
        complete = False

    tests = {}
    for test in sorted(nodes):
        unique = sorted(m for m in catches[test] if len(owners[m]) == 1)
        if test in unstable:
            label = "flaky"
        elif test in excluded:
            label = "unknown"
        elif catches[test]:
            label = "unique" if unique else "redundant"
        elif passed[test] and not unclear[test]:
            label = "weak"
        else:
            label = "unknown"
        seconds = times.get(test)
        if seconds is not None and (not math.isfinite(seconds) or seconds < 0):
            raise ValueError("invalid test duration")
        tests[test] = dict(classification=label, duration_s=seconds,
                           expensive=seconds is not None and seconds >= expensive_s,
                           catches=sorted(catches[test]), passed=sorted(passed[test]),
                           confirmed=sorted(repeated[test]), unique=unique, uncertain=sorted(unclear[test]))

    # Reverse deletion preserves at least one independently repeated witness per
    # caught mutation. Never propose dropping an entire group of equivalent tests.
    candidates = []
    remaining = {mid: set(ts) for mid, ts in confirmed.items() if ts}
    if complete:
        for t in sorted(nodes, key=lambda n: (-(times.get(n) or 0), n)):
            if (tests[t]["classification"] != "redundant" or unclear[t]
                    or catches[t] != repeated[t]):
                continue
            if all(len(remaining[m]) > 1 for m in catches[t]):
                candidates.append(t)
                for m in catches[t]:
                    remaining[m].remove(t)
    witnesses = {m: min(ts, key=lambda t: (times.get(t) or 0, t)) for m, ts in remaining.items()}
    counts = Counter(row["classification"] for row in tests.values())
    summary = dict(tests=len(tests), classifications={c: counts[c] for c in CLASSES},
                   candidate_count=len(candidates), unique_catches=sum(len(ts) == 1 for ts in owners.values()),
                   expensive=sum(r["expensive"] for r in tests.values()),
                   observed_catches=len(owners), confirmed_catches=len(witnesses))
    return dict(schema_version=1, snapshot=report.get("snapshot"), complete=complete, summary=summary, tests=tests,
                mutations=mutations, removal_candidates=candidates, witnesses=witnesses)


def add_parser(sub):
    from .cli import parse_duration
    parser = sub.add_parser("matrix", help="inspect detailed test-to-mutation evidence, one snapshot at a time")
    parser.add_argument("path", type=Path, help="check/audit JSON file or directory of report.json files")
    parser.add_argument("--json", type=Path, help="write private matrices with test and source names")
    parser.add_argument("--expensive", type=parse_duration, default=1.0, help="duration threshold (default 1s)")
    parser.set_defaults(handler=run)


def run(args):
    try:
        paths = sorted(args.path.rglob("report.json")) if args.path.is_dir() else [args.path]
        if not paths:
            raise ValueError("no report.json found; supply a detailed report, not anonymized metrics")
        if args.json and (args.json.name in ("metrics.json", "report.json", "feedback.jsonl")
                          or any(p.resolve() == args.json.resolve() for p in paths)):
            raise ValueError("choose a separate output file")
        reports = []
        for path in paths:
            report = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(report, dict) or report.get("schema_version", 1) != 1:
                raise ValueError(f"unsupported report schema in {path}")
            if report.get("tool") not in ("dyetb check", "dyetb audit") and "breaks" not in report:
                raise ValueError(f"{path} lacks detailed mutation results")
            report.setdefault("breaks", [])
            matrix = build_matrix(report, expensive_s=args.expensive)
            matrix.update(source=str(path), run_id=report.get("run_id"))
            summary = matrix["summary"]
            print(json.dumps(str(path)), "complete" if matrix["complete"] else "limited",
                  summary["classifications"], "expensive", summary["expensive"],
                  "review candidates", summary["candidate_count"])
            for name in matrix["removal_candidates"]:
                print("  Review", json.dumps(name))
            if args.json:
                reports.append(matrix)
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(dict(schema_version=1, reports=reports), indent=2, sort_keys=True)
                                 + "\n", encoding="utf-8")
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"dyetb matrix could not read evidence: {exc}", file=sys.stderr)
        return 2
