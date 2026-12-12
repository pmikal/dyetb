"""Resumable, exhaustive mutation evidence on one immutable project snapshot."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from . import __version__


def add_parser(sub):
    from .cli import parse_duration
    p = sub.add_parser("suite", help="audit all eligible source lines with the entire pytest suite")
    p.add_argument("path", nargs="?", type=Path, default=Path("."))
    p.add_argument("--out", type=Path, help="persistent results directory (default: PROJECT/.dyetb/suite)")
    p.add_argument("--budget", type=parse_duration, default=3600, help="wall time target per invocation")
    p.add_argument("--max-breaks", type=int, help="limit newly attempted mutations per invocation")
    p.add_argument("--refresh", action="store_true", help="start a new checkpoint generation")
    p.add_argument("--environment-key", default="", help="change when external test inputs change")
    p.set_defaults(handler=run)


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(data, f, sort_keys=True, indent=1)
        f.write("\n")
    os.replace(f.name, path)


@lru_cache(maxsize=1)
def _runner():
    # Fingerprint this invocation's loaded build once. Another process can
    # install a later build on disk while this invocation is still working.
    h = hashlib.sha256()
    for module in sorted(Path(__file__).parent.glob("*.py")):
        h.update(module.name.encode() + b"\0" + hashlib.sha256(module.read_bytes()).digest())
    return h.hexdigest()


def _snapshot(root, key):
    """Include fixture data, hidden files, package versions and the runner's own code."""
    from .workspace import IGNORE_DIRS
    from .xcache import env_key
    config = [_runner(), env_key(), key, sys.platform, os.environ.get("PYTEST_ADDOPTS"),
              os.environ.get("PYTHONPATH"), os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD")]
    h = hashlib.sha256(json.dumps(config).encode())

    def reraise(error):
        raise error

    for folder, dirs, names in os.walk(root, onerror=reraise):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        for name in dirs + sorted(n for n in names if n not in IGNORE_DIRS):
            p = Path(folder) / name
            if p.is_symlink():
                raise ValueError(f"cannot guarantee an isolated suite snapshot with symlink {p.relative_to(root)}")
            h.update(os.fsencode(p.relative_to(root)) + b"\0")
            h.update(str(p.stat().st_mode).encode() + b"\0")
            if p.is_dir():
                continue
            if not p.is_file():
                raise ValueError("suite inputs must be regular files")
            item = hashlib.sha256()
            with p.open("rb") as f:
                for block in iter(lambda: f.read(1024 * 1024), b""):
                    item.update(block)
            h.update(item.digest())
    return h.hexdigest()


class _Inconclusive(Exception):
    pass


def _judge(ws, mutation, changed, mapped, baseline, excluded, deadline):
    """Full runs preserve collection order, session fixtures and indirect/child-process effects."""
    def trial(mutated):
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            raise TimeoutError
        if mutated:
            with ws.swap(mutation.file, changed):
                r = ws.run_pytest(timeout=remaining, fresh=True)
        else:
            r = ws.run_pytest(timeout=remaining, fresh=True)
        if r.timed_out:
            raise TimeoutError
        if r.crashed or r.missing or r.collect_failed or r.returncode not in (0, 1, 5):
            raise _Inconclusive("execution_error")
        if set(r.tests) != baseline or set(r.collected) != baseline:
            raise _Inconclusive("test_set_changed")
        outcomes = {n: t["outcome"] for n, t in r.tests.items()}
        if any(outcomes.pop(t) != value for t, value in excluded.items()):
            raise _Inconclusive("excluded_test_changed")
        if set(outcomes.values()) - {"passed", "failed"}:
            raise _Inconclusive("unexpected_test_outcome")
        failed = {n for n, v in outcomes.items() if v == "failed"}
        if r.returncode == 1 and not failed:
            raise _Inconclusive("runner_error")
        return failed

    start = time.perf_counter()
    failed = trial(True)
    if failed and (trial(False) or trial(True) != failed):
        raise _Inconclusive("unstable_catches")
    # Compact sparse rows. Exclude unrelated passes from the evidence that a
    # test reached a mutation. Keep unexpected catches even without coverage.
    return dict(status="caught" if failed else "survived", how="fail" if failed else "",
                caught_by=sorted(failed), confirmed_catches=sorted(failed), tests_run=len(baseline),
                results={t: "failed" if t in failed else "passed" for t in set(mapped) | failed},
                wall_s=round(time.perf_counter() - start, 3))


class _Session:
    def __init__(self, state, limit):
        self.state, self.limit = state, limit
        self.attempted = self.reused = self.planned = 0
        self.reason = None

    def process(self, ws, models, todo, report, deadline):
        baseline = set(report["judges_screened"])
        rows = report["breaks"] = []
        self.planned = len(todo)
        report["findings"] = []
        excluded = report["stable_exclusions"]
        if set(report["set_aside"]) - excluded.keys():
            self.reason = "baseline_not_passing"
            return 3
        if len(baseline) != report["map"]["tests"]:
            self.reason = "baseline_mismatch"
            return 2
        if report["parse_errors"]:
            self.reason = "parse_error"
            return 2
        if not todo:
            self.reason = "no_reached_mutations"
            return 4
        # The checkpoint key includes the selected mutation, the set of clean
        # nodes and the mapped nodes. Never trust a row under a different plan.
        signature = hashlib.sha256(json.dumps([sorted(baseline), sorted(excluded.items())]).encode()).hexdigest()
        for b, mapped in todo:
            if time.perf_counter() >= deadline:
                self.reason = "budget"
                break
            key = hashlib.sha256(json.dumps([signature, b.id, sorted(mapped)]).encode()).hexdigest()
            path = self.state / "breaks" / (key + ".json")
            if path.exists():
                row = json.loads(path.read_text())
                if row.get("id") != b.id or row.get("status") not in ("caught", "survived"):
                    raise ValueError("invalid mutation checkpoint, retry with --refresh")
                self.reused += 1
            elif self.limit and self.attempted >= self.limit:
                self.reason = "max_breaks"
                continue
            else:
                self.attempted += 1
                try:
                    result = _judge(ws, b, models[b.file].apply(b), mapped, baseline, excluded, deadline)
                except TimeoutError:
                    self.reason = "budget"
                    break
                except _Inconclusive as exc:
                    report.setdefault("inconclusive", []).append({"id": b.id, "reason": str(exc)})
                    self.reason = "inconclusive"
                    continue
                row = dict(b.to_dict(), description=b.describe(), **result)
                _write(path, row)
            rows.append(row)
            if row["status"] == "survived":
                report["findings"].append(row)
        report["budget_ran_out"] = self.reason == "budget"
        report["budget"] = dict(breaks_possible=len(todo), breaks_tried=len(rows),
                                breaks_not_tried=len(todo) - self.attempted - self.reused)
        return 3 if self.reason else 0


def run(args):
    from .check import run_check
    from .matrix import build_matrix
    start = time.perf_counter()
    root = args.path.resolve()
    out = (args.out or root / ".dyetb" / "suite").resolve()
    if (not root.is_dir() or args.budget <= 0 or (args.max_breaks is not None and args.max_breaks < 1)
            or (out.is_relative_to(root) and not out.is_relative_to(root / ".dyetb"))):
        print("Use an existing project, positive limits and an output outside it or inside .dyetb.", file=sys.stderr)
        return 2
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    summary = dict(schema_version=1, version=__version__, snapshot=None, tests=0, tested=0,
                   planned=0, reused=0, attempted=0, budget_exhausted=False)
    report = {}
    code, reason = 2, "execution_error"
    try:
        # A stopped audit must never leave the previous result looking current.
        _write(out / "suite.json", dict(summary, status="running"))
        for name in ("matrix.json", "report.json"):
            (out / name).unlink(missing_ok=True)
        digest = _snapshot(root, args.environment_key)
        summary["snapshot"] = digest
        generation = out / "generation.json"
        if args.refresh or not generation.exists():
            _write(generation, os.urandom(16).hex())
        state = out / "state" / digest / str(json.loads(generation.read_text()))
        if not state.resolve().is_relative_to((out / "state" / digest).resolve()):
            raise ValueError("invalid generation")
        session = _Session(state, args.max_breaks)
        remaining = args.budget - (time.perf_counter() - start)
        if remaining <= 1:
            code, reason = 3, "budget"
        else:
            with tempfile.TemporaryDirectory() as work, (out / "progress.log").open("w") as log:
                raw = Path(work) / "check.json"
                code = run_check(str(root), all_lines=True, full=True, stop_first=False, use_fork=False,
                                 cache_dir=str(state / "cache"), budget_s=remaining, json_path=str(raw),
                                 out=log, progress_stream=log, suite=session)
                report = json.loads(raw.read_text())
            reason = session.reason or {0: "finished", 2: "baseline_error", 3: "budget", 4: "nothing_eligible"}[code]
            if report.get("parse_errors"):
                code, reason = 2, "parse_error"
            if digest != _snapshot(root, args.environment_key):
                # Prevent a mixed working tree from being reused even after a revert.
                _write(generation, os.urandom(16).hex())
                report = {}
                code, reason = 2, "snapshot_changed"
        summary.update(tested=len(report.get("breaks", [])), planned=session.planned, reused=session.reused,
                       attempted=session.attempted, tests=report.get("map", {}).get("tests", 0))
        report.update(schema_version=1, snapshot=digest, matrix_complete=code == 0, exit=code)
        report.setdefault("breaks", [])
        summary["excluded_tests"] = len(report.get("stable_exclusions", {}))
        _write(out / "report.json", report)
        if report.get("test_durations"):
            flaky = {n for n, why in report.get("set_aside", {}).items()
                     if why.startswith("run ") and why.endswith(": failed")}
            matrix = build_matrix(report, complete=code == 0, flaky=flaky)
            matrix["snapshot"] = digest
            _write(out / "matrix.json", matrix)
    except Exception as exc:
        print(f"dyetb suite: {exc}", file=sys.stderr)
        code, reason = 2, "execution_error"
    summary.update(status={0: "complete", 2: "error", 3: "partial", 4: "nothing_judged"}[code],
                   reason=reason, exit=code, budget_exhausted=reason == "budget",
                   wall_s=round(time.perf_counter() - start, 3))
    _write(out / "suite.json", summary)
    print(f"dyetb suite {summary['status']} ({reason})  {summary['tested']}/{summary['planned']} mutations  "
          f"{summary['reused']} reused  {summary['tests']} tests  {out}")
    return code
