"""Read-only comparison with GitHub's PR inventory, including PRs with no workflow."""
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .observe import digest


def add_parser(sub):
    p = sub.add_parser("reconcile", help="compare local observations with all PRs opened since a UTC date")
    p.add_argument("directory", type=Path)
    p.add_argument("--since", required=True, help="first PR creation date, YYYY-MM-DD (UTC)")
    p.add_argument("--repo", help="owner/repo, defaults to the current GitHub repository")
    p.add_argument("--json", type=Path, help="write counts and opaque PR keys")
    p.add_argument("--details", action="store_true", help="print PR numbers with missing data locally")
    p.set_defaults(handler=run)


def gh(*args):
    return json.loads(subprocess.check_output(["gh", *args], text=True, timeout=90))


def inventory(repo, since):
    # Sort by creation so recent updates to old PRs don't displace new records.
    page = 1
    seen = set()
    while True:
        rows = gh("api", f"repos/{repo}/pulls?state=all&sort=created&direction=desc&per_page=100&page={page}",
                  "--jq", "map({number,created_at,merged_at,head:{sha:.head.sha}})")
        for row in rows:
            if row["created_at"] < since:
                return
            if row["number"] not in seen:
                yield row
                seen.add(row["number"])
        if len(rows) < 100:
            return
        page += 1


def reconcile(repo, pulls, runs):
    by_pr = defaultdict(list)
    for row in runs:
        by_pr[row["pr_id"]].append(row)
    totals, gaps = Counter(), {}
    for pr in pulls:
        totals["opened"] += 1
        key = digest(f"{repo}#{pr['number']}")[:24]
        rows = by_pr[key]
        head = digest(pr["head"]["sha"])[:24]
        current = [r for r in rows if r.get("revision_id") == head]
        if pr.get("merged_at"):
            totals["merged"] += 1
        if rows:
            totals["any_observation"] += 1
        if current:
            totals["head_observed"] += 1
            if any(r["judged"] > 0 for r in current):
                totals["head_with_verdict"] += 1
            if any(r["status"] == "complete" for r in current):
                totals["head_completed"] += 1
            if all(r["status"] == "sampled_out" for r in current):
                totals["head_sampled_out"] += 1
        else:
            reason = "missing_head" if rows else "missing_pr"
            totals[reason] += 1
            gaps[key] = reason
            if pr.get("merged_at"):
                totals["merged_missing_head"] += 1
    keys = ("opened", "merged", "any_observation", "head_observed", "head_with_verdict",
            "head_completed", "head_sampled_out", "missing_pr", "missing_head", "merged_missing_head")
    return {"schema_version": 1, "counts": {k: totals[k] for k in keys}, "gaps": gaps}


def run(args):
    from .review import _load
    try:
        since = datetime.strptime(args.since, "%Y-%m-%d").strftime("%Y-%m-%dT00:00:00Z")
        repo = args.repo or gh("repo", "view", "--json", "nameWithOwner")["nameWithOwner"]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo):
            raise ValueError("expected owner/repo")
        if not args.directory.is_dir():
            raise ValueError("observation directory does not exist")
        runs = _load(args.directory).values() if any(args.directory.rglob("metrics.json")) else []
        pulls = list(inventory(repo, since))
        result = reconcile(repo, pulls, runs)
        result.update(since=since, checked_at=datetime.now(timezone.utc).isoformat())
        if args.json:
            if args.json.name in ("metrics.json", "feedback.jsonl", "report.json", "summary.json"):
                raise ValueError("choose a separate reconciliation file")
            args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        c = result["counts"]
        print(f"PRs opened since {since}  {c['opened']}  observed {c['any_observation']}  "
              f"current head observed {c['head_observed']}  with mutation verdict {c['head_with_verdict']}")
        print(f"Missing PRs {c['missing_pr']}  older revisions only {c['missing_head']}  "
              f"merged without current head data {c['merged_missing_head']}  sampled out {c['head_sampled_out']}")
        if args.details:
            for pr in pulls:
                key = digest(f"{repo}#{pr['number']}")[:24]
                if key in result["gaps"]:
                    print(f"#{int(pr['number'])}  {result['gaps'][key]}")
        return int(bool(result["gaps"] or c["head_sampled_out"]))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"dyetb reconcile could not read observations or GitHub inventory: {exc}", file=sys.stderr)
        return 2
