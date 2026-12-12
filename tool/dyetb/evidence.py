"""Aggregate separate evidence streams without pooling revisions or leaking test detail."""
import json
import math
import sys
from collections import Counter
from pathlib import Path


def add_parser(sub):
    p = sub.add_parser("digest", help="combine observation, intent, audit and historical counts")
    p.add_argument("directory", type=Path, help="directory with reports for one measurement window")
    p.add_argument("--json", type=Path)
    p.set_defaults(handler=digest)
    c = sub.add_parser("compare", help="compare two replay inventories by identical Git change")
    c.add_argument("before", type=Path)
    c.add_argument("after", type=Path)
    c.add_argument("--json", type=Path)
    c.set_defaults(handler=compare)


def read(path):
    if path.is_symlink():
        raise ValueError("refusing symlinked report")
    row = json.loads(path.read_text())
    if not isinstance(row, dict) or row.get("schema_version") != 1:
        raise ValueError(f"{path} has an unsupported schema")
    return row


def counts(row, keys):
    result = {}
    for key in keys.split():
        value = row.get(key)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError(f"invalid numeric field {key}")
        result[key] = value
    return result


def emit(data, dest):
    text = json.dumps(data, sort_keys=True, indent=2, allow_nan=False)
    if dest:
        if dest.name in ("metrics.json", "report.json", "summary.json", "matrix.json", "feedback.jsonl",
                         "suite.json", "attribution.json", "intent-counts.json", "replay.json", "inventory.json"):
            raise ValueError("choose a separate output filename")
        dest.write_text(text + "\n")
    print(text)
    return 0


def _digest(root):
    from .review import _load, summarize
    if not root.is_dir():
        raise ValueError("missing evidence directory")
    result = {"schema_version": 1}
    if any(root.rglob("metrics.json")):
        runs = {k: v for k, v in _load(root).items() if v["group"] != "replay"}
        if runs:
            summary = summarize(runs, root / "feedback.jsonl")
            for key in ("totals", "latest_totals"):
                result[key] = counts(summary[key], "runs prs judged_prs prs_with_findings findings "
                                      "budget_exhausted tried caught survived unstable wall_p50_s wall_p95_s")
    # Keep one record per independent audit, never sum repeated snapshots.
    audits = []
    for path in sorted(root.rglob("suite.json")):
        item = read(path)
        audit = counts(item, "tested planned reused tests wall_s")
        audit["complete"] = item.get("status") == "complete"
        matrix = path.with_name("matrix.json")
        if matrix.is_file() and item.get("snapshot"):
            data = read(matrix)
            if data.get("snapshot") != item["snapshot"]:
                raise ValueError("audit and matrix are from different snapshots")
            audit["classifications"] = counts(data["summary"]["classifications"], "unique redundant weak flaky unknown")
            if audit["complete"] and data.get("complete") is True:
                audit["review_candidates"] = counts(data["summary"], "candidate_count")["candidate_count"]
        audits.append(audit)
    if audits:
        result["audits"] = audits
    for name in ("replay", "attribution"):
        stream = []
        for path in sorted(root.rglob(name + ".json")):
            item = read(path)
            if name == "replay":
                row = counts(item, "total attempted remaining reused judged_commits findings")
                row["shallow"] = item.get("shallow") is True
            else:
                row = counts(item["totals"], "analyzed confirmed_events unresolved_fixes distinguished "
                             "observation_overlap_fixes replay_overlap_fixes")
                row["complete"] = item.get("complete") is True
            stream.append(row)
        if stream:
            result[name] = stream
    seen = {}
    for path in root.rglob("intent-counts.json"):
        row = read(path)
        if seen.setdefault(row["run_id"], row) != row:
            raise ValueError("conflicting intent run IDs")
    if seen:
        rows = list(seen.values())
        totals = {"runs": len(rows), "cost_observed_runs": sum(r.get("cost_usd") is not None for r in rows)}
        for key in ("cost_usd", "input_tokens", "output_tokens", "verified", "mutation_trials", "calls"):
            values = [counts(r, key)[key] for r in rows]
            totals[key] = sum(values) if None not in values else None
        for key, fields in (("intent", "passed candidate skipped error budget inconsistent"),
                            ("judgments", "likely_defect invalid_expectation uncertain")):
            totals[key] = {k: sum(counts(r[key], k)[k] or 0 for r in rows) for k in fields.split()}
        totals["incomplete"] = sum(r["status"] != "complete" for r in rows)
        result["autonomous"] = totals
    if len(result) == 1:
        raise ValueError("no measurement reports found")
    return result


def digest(args):
    try:
        return emit(_digest(args.directory), args.json)
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
        print(f"dyetb digest: {exc}", file=sys.stderr)
        return 2


def _index(path):
    data = read(path / "replay.json" if path.is_dir() else path)
    result = {}
    for item in data["records"]:
        key = (item["head_sha"], item["base"])
        if key in result:
            raise ValueError("duplicate revision in replay inventory")
        result[key] = item
    return result


def compare(args):
    try:
        left, right = _index(args.before), _index(args.after)
        common = left.keys() & right.keys()
        if not common:
            raise ValueError("no shared Git changes")
        output = {"schema_version": 1, "shared": len(common), "only_before": len(left) - len(common),
                  "only_after": len(right) - len(common)}
        changes = Counter()
        for key in common:
            pair = left[key], right[key]
            measured = [r.get("judged", 0) > 0 for r in pair]
            if not all(measured):
                changes["lost_verdict" if measured[0] else "gained_verdict" if measured[1] else "neither_judged"] += 1
            elif any(r["status"] != "complete" for r in pair):
                changes["partial_pair"] += 1
            else:
                before, after = (r["findings"] for r in pair)
                changes["more_findings" if after > before else "fewer_findings" if after < before else "same_count"] += 1
        output["pairs"] = dict(changes)
        return emit(output, args.json)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(f"dyetb compare: {exc}", file=sys.stderr)
        return 2
