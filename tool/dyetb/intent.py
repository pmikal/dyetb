"""Replay independently specified pytest expectations against the current tree."""
import argparse
import ast
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__
from .config import ConfigError
from .workspace import Workspace


def add_parser(sub):
    from .cli import parse_duration
    parser = sub.add_parser("intent", help="run independent requirements twice against the current code")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--path", default=".")
    parser.add_argument("--budget", type=parse_duration, default=120.0)
    parser.add_argument("--json", type=Path)
    parser.set_defaults(handler=run)

    draft = sub.add_parser("propose-intent", help="draft independent tests from a spec for manual review")
    draft.add_argument("spec", type=Path)
    draft.add_argument("--out", type=Path, required=True, help="new directory for the manifest and inert test drafts")
    draft.add_argument("--budget", type=parse_duration, default=120.0)
    draft.add_argument("--command", nargs=argparse.REMAINDER, required=True,
                       help="trusted local adapter executable and arguments (last option, no shell)")
    draft.set_defaults(handler=propose)


# Loaded with -p only for intent runs. An ordinary pytest failure can also
# mean a fixture or the application raised an exception before the assertion.
def pytest_addoption(parser):
    parser.addoption("--dyetb-intent-report")


def pytest_exception_interact(node, call, report):
    site = "error"
    if call.when == "call" and call.excinfo is not None and call.excinfo.errisinstance(AssertionError):
        frame = call.excinfo.traceback[-1]
        if Path(frame.path).resolve() == Path(node.path).resolve():
            site = str(frame.lineno + 1)
    with open(node.config.getoption("--dyetb-intent-report"), "a") as stream:
        stream.write(site + "\n")


def _requirements(data, root):
    rows = data.get("requirements") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty requirements list")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                for k in ("id", "expectation", "test")):
            raise ValueError("each entry needs id, expectation and test strings")
        if row["id"] in seen:
            raise ValueError("duplicate requirement id")
        seen.add(row["id"])
        name, _, test = row["test"].partition("::")
        if (not test or name.startswith(("-", "@")) or not name.endswith(".py")
                or any(c in row["test"] for c in "\n\r\0")
                or Path(name).is_absolute() or ".." in Path(name).parts
                or not (root / name).resolve().is_relative_to(root)):
            raise ValueError("test must be an exact project-relative pytest node id")
    return rows


def _trial(ws, node, deadline):
    marker = Path(ws.tmp) / "failure-sites"
    marker.unlink(missing_ok=True)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return "budget"
    result = ws.run_pytest(nodeids=[node], timeout=remaining, fresh=True,
                           extra=("-p", "dyetb.intent", "--dyetb-intent-report=" + str(marker)))
    if result.timed_out or time.monotonic() >= deadline:
        return "budget"
    if (result.crashed or result.collect_failed or result.missing
            or result.collected != [node] or set(result.tests) != {node}):
        return "error"
    status = result.tests[node]["outcome"]
    if result.returncode == 0 and not marker.exists():
        if status == "passed":
            return "passed"
        if status in ("skipped", "xfailed", "xpassed"):
            return "skipped"
    if status == "failed" and result.returncode == 1 and marker.exists():
        site = marker.read_text().strip()
        if site.isdecimal():
            return "assertion at line " + site
    return "error"


def _verdict(runs):
    if "budget" in runs:
        return "budget"
    if "error" in runs:
        return "error"
    if runs[0] != runs[1]:
        return "inconsistent"
    return "candidate" if runs[0].startswith("assertion") else runs[0]


def run(args):
    start = time.monotonic()
    deadline = start + args.budget
    report = {"tool": "dyetb intent", "schema_version": 1, "version": __version__,
              "budget_s": args.budget, "results": []}
    try:
        raw = args.manifest.read_bytes()
        report["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
        rows = _requirements(json.loads(raw), Path(args.path).resolve())
        ws = Workspace(args.path)
        try:
            for row in rows:
                runs = []
                for _ in range(2):
                    runs.append(_trial(ws, row["test"], deadline))
                    if runs[-1] == "budget":
                        break
                verdict = _verdict(runs)
                report["results"].append({"id": row["id"], "test": row["test"],
                                          "runs": runs, "verdict": verdict})
                print("%s  %s  %s" % (verdict, row["id"], row["test"]))
        finally:
            ws.close()
        verdicts = {result["verdict"] for result in report["results"]}
        code = next((rc for name, rc in [("budget", 3), ("error", 2), ("skipped", 4),
                                         ("inconsistent", 4), ("candidate", 1)] if name in verdicts), 0)
        if "candidate" in verdicts:
            print("Review each repeated assertion failure against the original requirement.")
    except (ValueError, OSError, ConfigError) as exc:
        print("dyetb intent could not run: %s" % exc, file=sys.stderr)
        code = 2
    report.update(exit=code, wall_s=round(time.monotonic() - start, 3))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return code


def _adapter(command, spec, timeout):
    # Avoid passing the repository as context. This is not a security sandbox.
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as output:
        with subprocess.Popen(command, cwd=work, stdin=subprocess.PIPE, stdout=output,
                              stderr=subprocess.DEVNULL, start_new_session=True) as proc:
            try:
                proc.communicate(input=spec, timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    proc.kill()
                raise
            if proc.returncode:
                raise ValueError("adapter exited with code %d" % proc.returncode)
        output.seek(0)
        data = output.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("adapter response exceeds 1 MiB")
        return json.loads(data.decode("utf-8"))


def _drafts(data, spec_hash):
    rows = data.get("requirements") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty requirements list")
    manifest = {"schema_version": 1, "version": __version__, "spec_sha256": spec_hash, "requirements": []}
    files = {}
    seen = set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                for k in ("id", "expectation", "source")):
            raise ValueError("each proposal needs id, expectation and source strings")
        if row["id"] in seen:
            raise ValueError("duplicate requirement id")
        seen.add(row["id"])
        source = row["source"]
        tree = ast.parse(source)
        compile(tree, "<proposal>", "exec")  # syntax checks only
        tests = [fn for fn in tree.body if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and fn.name.startswith("test_")]
        if len(tests) != 1 or not any(isinstance(n, ast.Assert) for n in ast.walk(tests[0])):
            raise ValueError("each proposal needs one top-level test_ function containing an assert")
        # No model-supplied filenames. The text files cannot be collected by pytest.
        name = "test_intent_%s_%03d.py" % (spec_hash[:12], i)
        raw = source.encode("utf-8")
        files[name + ".txt"] = raw
        manifest["requirements"].append({
            "id": row["id"], "expectation": row["expectation"],
            "test": "tests/%s::%s" % (name, tests[0].name),
            "draft": name + ".txt", "draft_sha256": hashlib.sha256(raw).hexdigest(),
        })
    files["requirements.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    return files


def propose(args):
    try:
        if not args.command:
            raise ValueError("--command requires an executable")
        if args.out.exists() or args.out.is_symlink():
            raise ValueError("--out must be a new directory")
        spec = args.spec.read_bytes()
        if not spec.decode("utf-8").strip():
            raise ValueError("spec is empty")
        data = _adapter(args.command, spec, args.budget)
        drafts = _drafts(data, hashlib.sha256(spec).hexdigest())
        args.out.mkdir(mode=0o700, parents=True)
        for name, raw in drafts.items():
            with (args.out / name).open("xb") as stream:
                stream.write(raw)
    except subprocess.TimeoutExpired:
        print("dyetb propose-intent: adapter budget exhausted", file=sys.stderr)
        return 3
    except (OSError, ValueError, SyntaxError, RecursionError, OverflowError) as exc:
        print("dyetb propose-intent could not run: %s" % exc, file=sys.stderr)
        return 2
    print("Review %d draft(s) in %s against the spec. No tests were run." % (len(drafts) - 1, args.out))
    return 0
