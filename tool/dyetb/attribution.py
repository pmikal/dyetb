"""Offline regression triage. Commit messages and blame never prove a production escape."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from . import __version__
from .gitdiff import is_test_name, is_test_path

SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
SIGNALS = {
    "fix": re.compile(r"\b(?:fix(?:es|ed|ing)?|bugfix|hotfix|regression|patch|bug)\b", re.I),
    "revert": re.compile(r"\b(?:reverts?|rollback|roll back)\b", re.I),
    "incident": re.compile(r"\b(?:incident|outage|postmortem|sev[- ]?[01]|inc-\d+)\b", re.I),
}
REVERT = re.compile(r"^This reverts commit ([a-f0-9]{40,64})[.,]?", re.M)
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+", re.M)


def add_parser(sub):
    from .cli import parse_duration
    p = sub.add_parser("attribute", help="trace candidate fixes to earlier changes and observed findings")
    p.add_argument("path", nargs="?", type=Path, default=Path("."))
    p.add_argument("--since", default="90d", help="first-parent history, e.g. 90d")
    p.add_argument("--observations", type=Path, action="append", default=[], help="directory with private reports")
    p.add_argument("--events", type=Path, help="reviewed production events JSON")
    p.add_argument("--budget", type=parse_duration, default=600)
    p.add_argument("--replay-tests", action="store_true", help="run changed test files on the fix and its parent")
    p.add_argument("--trust-history", action="store_true", help="allow executing historical project code locally")
    p.add_argument("--json", type=Path, help="private attribution report")
    p.set_defaults(handler=run)


def _left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _git(root, deadline, *args):
    p = subprocess.run(["git", "-C", str(root), "--literal-pathspecs", "-c", "core.quotePath=false", *args],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=_left(deadline),
                       env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})
    if p.returncode:
        raise ValueError(f"git {args[0]} failed. Check the repository and available history.")
    return p.stdout.decode("utf-8", "surrogateescape")


def _events(path):
    events = defaultdict(list)
    if path:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            raise ValueError("expected an events array")
        ids = set()
        for row in data["events"]:
            if (not isinstance(row, dict) or row.get("confirmed") is not True
                    or not isinstance(row.get("id"), str) or not row["id"].strip() or row["id"] in ids
                    or not SHA.fullmatch(str(row.get("fix")))
                    or ("introduced" in row and not SHA.fullmatch(str(row["introduced"])))):
                raise ValueError("each event needs confirmed=true, a unique id and full lowercase commit hashes")
            ids.add(row["id"])
            events[row["fix"]].append(row)
    return events


def _index(directories, deadline):
    by_commit, by_pr = defaultdict(list), defaultdict(list)
    seen, skipped = set(), 0
    for directory in directories:
        if not directory.is_dir():
            raise ValueError("observation directory does not exist")
        for path in directory.rglob("report.json"):
            _left(deadline)
            if path.is_symlink() or path.parent.is_symlink():
                skipped += 1
                continue
            report = json.loads(path.read_text(encoding="utf-8"))
            locator = report.get("locator") or {}
            head = locator.get("head_sha")
            run = report.get("run_id")
            if not isinstance(run, str) or not run or not SHA.fullmatch(str(head)):
                skipped += 1
                continue
            if run in seen:
                continue
            seen.add(run)
            metrics = path.with_name("metrics.json")
            group = report.get("group")
            if metrics.is_file() and not metrics.is_symlink():
                row = json.loads(metrics.read_text(encoding="utf-8"))
                if row.get("run_id") != run:
                    raise ValueError("mismatched detail and metrics run IDs")
                group = row.get("group", group)
            kind = "replay" if group == "replay" else "observation"
            locations = defaultdict(list)
            for item in report.get("findings", []):
                if item.get("status") == "survived":
                    locations[item["file"], item["line"]].append(item["id"])
            entry = (run, kind, locations)
            by_commit[head].append(entry)
            if locator.get("pr_number"):
                by_pr[int(locator["pr_number"])].append(entry)
    return by_commit, by_pr, len(seen), skipped


def _trace(git, parent, fix):
    """Trace removed lines to their original file and line, even after offsets and renames."""
    paths = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
                "--diff-filter=AMDT", parent, fix, "--").split("\0")
    blamed, tests = defaultdict(set), []
    for path in paths:
        if not path.endswith(".py"):
            continue
        if is_test_path(path):
            if is_test_name(path) and Path(path).name != "conftest.py":
                tests.append(path)
            continue
        diff = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "-U0",
                   parent, fix, "--", path)
        ranges = []
        for start, n in HUNK.findall(diff):
            if n != "0":
                ranges.extend(["-L", f"{start},+{n or '1'}"])
        if not ranges:
            continue
        raw = git("blame", "--line-porcelain", *ranges, parent, "--", path)
        for line in raw.split("\n"):
            if re.match(r"^[0-9a-f]{40,64} ", line):
                sha, original = line.split()[:2]
            elif line.startswith("filename "):
                source = line[len("filename "):]
            elif line.startswith("\t") and line.strip() and not line.lstrip().startswith("#"):
                blamed[sha].add((source, int(original)))
    return blamed, tests


def _links(git, origin, lines, index):
    by_commit, by_pr, _, _ = index
    matches = [(r, "commit") for r in by_commit.get(origin, ())]
    if by_pr:
        title = git("show", "-s", "--format=%s", origin).strip()
        pr = re.search(r"(?:\(#(\d+)\)$|^Merge pull request #(\d+)\b)", title)
        if pr:
            linked = by_pr.get(int(pr[1] or pr[2]), ())
            matches.extend((r, "pr_number") for r in linked if r not in by_commit.get(origin, ()))
    return [dict(run_id=run, kind=kind, linked_by=method,
                 finding_ids=sorted({fid for loc in lines for fid in locations.get(loc, ())}))
            for (run, kind, locations), method in matches]


def _corrective(parent, fix, tests, root, deadline):
    """Replay the same test files twice per version. A crash or missing import proves nothing."""
    from .replay import snapshot
    from .workspace import Workspace
    if not tests:
        return {"status": "no_corrective_tests"}
    with tempfile.TemporaryDirectory() as work:
        fixed, previous = Path(work) / "fixed", Path(work) / "previous"
        snapshot(root, fix, fixed, timeout=_left(deadline))
        snapshot(root, parent, previous, timeout=_left(deadline))
        files = [p for p in tests if (fixed / p).is_file() and not p.startswith(("-", "@"))]
        if not files:
            return {"status": "no_corrective_tests"}
        for path in files:
            dest = previous / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fixed / path, dest)
        nodes = None
        repeated = None
        for tree in (fixed, previous):
            for _ in range(2):
                ws = Workspace(str(tree))
                try:
                    result = ws.run_pytest(files=files, timeout=_left(deadline), fresh=True)
                finally:
                    ws.close()
                if result.timed_out:
                    raise TimeoutError
                outcomes = {node: v["outcome"] for node, v in result.tests.items()}
                if (result.crashed or result.missing or result.collect_failed or not outcomes
                        or result.returncode not in (0, 1)
                        or any(o not in ("passed", "failed") for o in outcomes.values())
                        or (nodes is not None and set(outcomes) != nodes)):
                    return {"status": "inconclusive"}
                nodes = set(outcomes)
                failures = {node for node, o in outcomes.items() if o == "failed"}
                if bool(failures) != bool(result.returncode):
                    return {"status": "inconclusive"}
                if tree == fixed:
                    if failures:
                        return {"status": "failed_on_fix"}
                elif repeated is None:
                    repeated = failures
                elif failures != repeated:
                    return {"status": "inconsistent"}
        return {"status": "distinguished" if repeated else "passed_on_both",
                "test_count": len(nodes), "failed_on_parent": sorted(repeated)}


def _analyze(git, fix, parent, body, signals, confirmed, index):
    row = dict(fix=fix, parent=parent, signals=signals, origins=[],
               confirmed_event_ids=[e["id"] for e in confirmed],
               confirmed_origins={e["id"]: e["introduced"] for e in confirmed if "introduced" in e})
    if not parent:
        row["status"] = "no_parent"
        return row, []
    blamed, tests = _trace(git, parent, fix)
    supplied = {e["introduced"] for e in confirmed if "introduced" in e}
    reverts = set(REVERT.findall(body))
    for sha in sorted(set(blamed) | supplied | reverts):
        if sha not in blamed:
            try:
                git("merge-base", "--is-ancestor", sha, parent)
            except ValueError:
                if sha in supplied:
                    raise ValueError("supplied origin must be an ancestor of the fix parent")
                row["unresolved_revert"] = True
                continue
        evidence = []
        if sha in supplied:
            evidence.append("confirmed_origin")
        if sha in reverts:
            evidence.append("revert_reference")
        if sha in blamed:
            evidence.append("line_blame")
        lines = blamed.get(sha, set())
        links = _links(git, sha, lines, index)
        row["origins"].append(dict(commit=sha, evidence=evidence, changed_lines=len(lines),
                                   confidence="confirmed" if sha in supplied else "medium" if sha in reverts else "low",
                                   links=links))
    row["status"] = "linked" if row["origins"] else "no_origin"
    return row, tests


def run(args):
    started = time.monotonic()
    deadline = started + args.budget
    report = dict(schema_version=1, version=__version__, since=args.since, fixes=[], complete=False)
    try:
        if args.json and (args.json.name in {"metrics.json", "report.json", "feedback.jsonl"}
                          or (args.events and args.json.resolve() == args.events.resolve())):
            raise ValueError("use a distinct attribution output file")
        if args.replay_tests and not args.trust_history:
            raise ValueError("--replay-tests executes historical code and requires --trust-history")
        if not re.fullmatch(r"[1-9]\d*d", args.since) or args.budget <= 0:
            raise ValueError("provide a positive day count such as 90d and a positive budget")
        root = args.path.resolve()
        def git(*args):
            return _git(root, deadline, *args)
        if git("rev-parse", "--show-prefix").strip():
            raise ValueError("run attribute at the repository root")
        events = _events(args.events)
        index = _index(args.observations, deadline)
        report.update(indexed_reports=index[2], unlinked_reports=index[3],
                      shallow=git("rev-parse", "--is-shallow-repository").strip() == "true")
        log = git("log", "--first-parent", "--format=%H%x00%P%x00%B", "-z",
                  "--since=" + args.since[:-1] + " days ago", "HEAD", "--").split("\0")
        history = list(zip(log[::3], log[1::3], log[2::3]))
        report["commits_scanned"] = len(history)
        candidates = []
        for fix, parents, body in history:
            signals = [k for k, pattern in SIGNALS.items() if pattern.search(body)]
            if signals or fix in events:
                candidates.append((fix, parents.split(" ")[0], body, signals))
        report["candidates"] = len(candidates)
        in_scope = {c[0] for c in candidates}
        report["events_outside_history"] = sum(len(v) for k, v in events.items() if k not in in_scope)
        for fix, parent, body, signals in candidates:
            _left(deadline)
            row, tests = _analyze(git, fix, parent, body, signals, events.get(fix, []), index)
            report["fixes"].append(row)
            if args.replay_tests and parent:
                try:
                    row["replay"] = _corrective(parent, fix, tests, root, deadline)
                except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
                        row["replay"] = {"status": "budget"}
                        raise
                    row["replay"] = {"status": "inconclusive", "reason": type(exc).__name__}
        report["complete"] = not (report["shallow"] or report["events_outside_history"])
    except (TimeoutError, subprocess.TimeoutExpired):
        report["budget_exhausted"] = True
    except (ValueError, KeyError, TypeError, OSError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"dyetb attribute could not run: {exc}", file=sys.stderr)
        return 2
    rows = report["fixes"]
    totals = dict(analyzed=len(rows), confirmed_events=sum(len(r["confirmed_event_ids"]) for r in rows),
                  unresolved_fixes=sum(not r["origins"] for r in rows),
                  distinguished=sum(r.get("replay", {}).get("status") == "distinguished" for r in rows))
    for kind in ("observation", "replay"):
        totals[kind + "_overlap_fixes"] = sum(
            any(link["kind"] == kind and link["finding_ids"] for origin in row["origins"] for link in origin["links"])
            for row in rows)
    report.update(totals=totals, wall_s=round(time.monotonic() - started, 3))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=args.json.parent, delete=False) as out:
            json.dump(report, out, indent=2, sort_keys=True)
            out.write("\n")
        os.replace(out.name, args.json)
    print(f"Analyzed {len(rows)} candidate fixes, {totals['confirmed_events']} confirmed production events, "
          f"{totals['observation_overlap_fixes']} with observed line overlap, "
          f"{totals['replay_overlap_fixes']} with retrospective overlap.")
    if not report["complete"]:
        print("Incomplete attribution. Check history depth, event window and budget.")
    return 0 if report["complete"] else 3
