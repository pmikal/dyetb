"""Non-intervening runs. Keep this module importable before installing pytest."""
import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import __version__

TIMINGS = ("copy_s", "choosing_s", "coverage_map_s", "screening_s", "fork_server_s",
           "setup_s", "breaking_s", "widening_s", "survivor_checks_s", "total_s")
LINE_COUNTS = ("reached", "filtered", "nothing_to_break", "unreached", "import_only",
               "only_set_aside_tests", "only_failing_tests", "unreached_budget", "not_tried_budget",
               "not_judged_unreliable", "not_judged_uncollected", "not_judged_deferred", "not_judged_map")


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def selected(key, percent):
    if not 0 <= percent <= 100:
        raise ValueError("sample must be between 0 and 100")
    return int(digest(key)[:16], 16) % 100 < percent


def add_parser(sub):
    from .cli import parse_duration
    p = sub.add_parser("observe", help="measure a change without commenting or enforcing a verdict")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--out", required=True, type=Path, help="fresh directory for this observation")
    p.add_argument("--base")
    p.add_argument("--budget", type=parse_duration, default=300)
    p.add_argument("--key", required=True, help="stable repository and PR key, hashed in metrics")
    p.add_argument("--sample", type=int, default=100, metavar="PERCENT")
    p.add_argument("--group", choices=("observation", "A", "B", "C", "D"), default="observation")
    p.add_argument("--intent", type=Path, help="independent requirements manifest relative to project")
    p.add_argument("--no-fork", action="store_true")
    p.add_argument("--setup-failed", action="store_true", help="record an environment setup failure")
    p.set_defaults(handler=observe)


def _reason(report, status, exhausted, lines, failed):
    if report.get("collection_failure"):
        return "collection_failed"
    if report.get("map", {}).get("outside_copy"):
        return "imports_outside_copy"
    if status == "error":
        return "check_error"
    if exhausted:
        return {"collecting the tests": "collection_budget", "the coverage map": "mapping_budget",
                "flaky-test screening": "screening_budget"}.get(
                    report.get("setup_unfinished", {}).get("phase"), "mutation_budget")
    if report.get("parse_errors"):
        return "parse_error"
    if failed or report.get("map", {}).get("collection_incomplete") or lines["not_judged_uncollected"]:
        return "collection_incomplete"
    if report.get("short_circuit"):
        return "no_mutation_available"
    if report.get("nothing_judged") == "no changed Python lines outside tests":
        return "outside_source" if report.get("outside_source") else "no_source_changes"
    if lines["not_judged_unreliable"] or lines["only_set_aside_tests"]:
        return "unreliable_tests"
    if lines["only_failing_tests"] or report.get("map", {}).get("not_passing_clean"):
        return "baseline_not_passing"
    if status == "nothing_judged":
        return "unreached" if lines["unreached"] else "no_eligible_tests"
    return "incomplete" if status == "partial" else "finished"


def measurement(report, rc):
    """Allowlist the export. Detailed paths, diffs, arguments and test names stay local."""
    breaks = report.get("breaks", [])
    counts = Counter(b["status"] for b in breaks)
    judged = sum(counts[k] for k in ("caught", "survived", "unstable"))
    lines = Counter()
    for file in report.get("files", {}).values():
        lines.update(file.get("counts", {}))
    missing = report.get("selection_not_collected", [])
    failed = sum(m["kind"] == "error" for m in missing) + int("collection_failure" in report)
    exhausted = rc == 3 or bool(report.get("budget_ran_out"))
    # Preserve the check command's established verdicts, but never confuse an
    # interrupted pytest process with evidence that a specific test failed.
    catches = Counter(b.get("how", "") for b in breaks if b["status"] == "caught")
    non_test = counts["caught"] - catches["fail"]
    incomplete = (report.get("map", {}).get("collection_incomplete") or non_test or exhausted or failed or report.get("parse_errors") or judged < len(breaks)
                  or counts["unstable"] or report.get("map", {}).get("not_passing_clean")
                  or any(lines[k] for k in LINE_COUNTS[5:]))
    if rc not in (0, 1, 3, 4) or report.get("exit") != rc:
        status = "error"
    elif not judged:
        status = "nothing_judged"
    elif incomplete or rc == 4:
        status = "partial"
    else:
        status = "complete"
    # certain: False for a "not certain" finding (checked against part of the tests that could notice it)
    findings = [{"id": b["id"], "operator": b["operator"], "status": b["status"], "certain": not b.get("checked_against"),
                 **({"unmapped_test_files": b["unmapped_test_files"]} if b.get("unmapped_test_files") else {})}
                for b in report.get("findings", []) if re.fullmatch("[a-f0-9]{12}", b["id"])
                and b["operator"] in ("AOR", "LCR", "ROR", "UOI", "SBR", "EXT")
                and b["status"] in ("survived", "unstable")]
    reason = _reason(report, status, exhausted, lines, failed)
    if reason == "incomplete":
        reason = "non_test_catch" if non_test else "unstable" if counts["unstable"] else reason
    return dict(fork_dropped=bool(report.get("fork_server", {}).get("dropped")),
                status=status, reason=reason, check_exit=rc, test_failures=catches["fail"],
                non_test_catches=non_test, timeout_catches=catches["timeout"], budget_exhausted=exhausted, tried=len(breaks),
                judged=judged, caught=counts["caught"], survived=counts["survived"],
                unstable=counts["unstable"], findings=findings,
                hidden=len(report.get("marked_hidden", [])),
                over_cap=len(report.get("cap", {}).get("over_cap_not_shown", [])),
                parse_errors=len(report.get("parse_errors", [])), collection_errors=failed,
                uncollected_files=len(missing), mapped_tests=report.get("map", {}).get("tests"),
                screened_tests=report.get("screened_tests"),
                breaks_not_tried=report.get("budget", {}).get("breaks_not_tried"),
                unmeasured_files=len(report.get("outside_source", [])),
                lines={k: lines[k] for k in LINE_COUNTS},
                timing={k: report["timing"][k] for k in TIMINGS if k in report.get("timing", {})},
                cache={k: report["cache"][k] for k in ("hits", "misses", "warm")
                       if k in report.get("cache", {})},
                cache_state=(report.get("cache_state") or {}).get("state"),
                cache_percent=(report.get("cache_state") or {}).get("percent"))


def _intent(a, start, metrics, out):
    """Reserve up to half the observation budget for independent expectations."""
    from . import intent
    manifest = (Path(a.path) / a.intent).resolve()
    args = argparse.Namespace(path=a.path, manifest=manifest, budget=a.budget / 2,
                              json=out / "intent.json")
    with (out / "intent.txt").open("x") as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        code = intent.run(args)
    detail = json.loads(args.json.read_text())
    counts = Counter(row["verdict"] for row in detail["results"])
    if code == 2 and not counts:
        counts["error"] = 1
    metrics["intent"] = dict(counts)
    metrics["intent_exit"] = code
    metrics["intent_wall_s"] = round(time.monotonic() - start, 3)
    return detail


def _clean_head(path):
    """Only attach a commit when the actual local working tree represents it."""
    def git(*args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True,
                                       stderr=subprocess.DEVNULL, timeout=5).strip()
    try:
        # Ignore only dyetb's untracked output. Tracked changes there still matter.
        if git("diff", "--name-only", "HEAD", "--", "."):
            return None
        if git("ls-files", "--others", "--exclude-standard", "--", ".", ":(exclude).dyetb/**"):
            return None
        return git("rev-parse", "--verify", "HEAD")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def observe(a):
    if not a.key or not 0 <= a.sample <= 100 or a.budget <= 0:
        print("Provide a nonempty key, sample from 0 to 100 and positive budget.")
        return 2
    start = time.monotonic()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        print("Observation directory must be empty. Choose a new --out for each run.")
        return 2
    metrics = dict(schema_version=1, version=__version__, run_id=uuid.uuid4().hex,
                   timestamp=datetime.now(timezone.utc).isoformat(), pr_id=digest(a.key)[:24],
                   group=a.group, sample=a.sample, budget_s=a.budget, **measurement({}, None))
    path = out / "report.json"
    if not selected(a.key, a.sample):
        metrics.update(status="sampled_out", reason="sampled_out")
    elif a.setup_failed:
        metrics.update(error_phase="setup", reason="setup_error")
    else:
        try:
            from .check import run_check
            head = None if os.environ.get("DYETB_PR_HEAD_SHA") else _clean_head(a.path)
            intent = _intent(a, start, metrics, out) if a.intent else None
            remaining = max(0, a.budget - (time.monotonic() - start))
            with (out / "report.txt").open("x") as log:
                rc = run_check(a.path, base=a.base, budget_s=remaining, json_path=str(path),
                               use_fork=not a.no_fork, quiet=True, out=log)
            report = json.loads(path.read_text()) if path.exists() else {}
            metrics.update(measurement(report, rc))
            report.update(run_id=metrics["run_id"], schema_version=1)
            if head and head == _clean_head(a.path):
                report["locator"] = {"head_sha": head, "base": report.get("base")}
                metrics["revision_id"] = digest(head)[:24]
            if intent:
                report["intent"] = intent
                if metrics["intent_exit"] == 3:
                    metrics["budget_exhausted"] = True
                if metrics["intent_exit"] in (2, 3, 4) and metrics["status"] == "complete":
                    metrics.update(status="partial", reason="intent_incomplete")
            path.write_text(json.dumps(report, indent=1) + "\n")
        except Exception as exc:
            metrics.update(status="error", reason="check_error")
            (out / "error.txt").write_text(f"{type(exc).__name__}: {exc}\n")
        if metrics["status"] == "error":
            metrics["error_phase"] = "check"
    metrics["wall_s"] = round(time.monotonic() - start, 3)
    tmp = out / "metrics.tmp"
    tmp.write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, out / "metrics.json")
    print(f"dyetb observe {metrics['run_id']} {metrics['status']} "
          f"({metrics['judged']} judged, {len(metrics['findings'])} findings)")
    return 2 if metrics["status"] == "error" else 0
