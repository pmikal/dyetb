"""Generate from an independent specification and evaluate only in an isolated runner."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import uuid

from . import __version__, intent, tasks

VERDICTS = ("passed", "candidate", "skipped", "error", "budget", "inconsistent")
JUDGMENTS = ("likely_defect", "invalid_expectation", "uncertain")


def add_parser(sub):
    from .cli import parse_duration
    p = sub.add_parser("auto-intent", help="generate independent tests and run them inside a disposable container")
    p.add_argument("spec", type=Path)
    p.add_argument("--path", type=Path, default=Path("."))
    p.add_argument("--image", required=True, help="local trusted image containing project dependencies")
    p.add_argument("--out", type=Path, required=True, help="new directory for private evidence and counts")
    p.add_argument("--budget", type=parse_duration, default=300.0)
    p.add_argument("--attempts", type=int, default=1, help="maximum generation attempts for invalid drafts")
    p.add_argument("--max-cost-usd", type=float, help="require metered adapters that enforce the remaining allowance")
    p.add_argument("--base", help="pre-change Git revision for context files")
    p.add_argument("--context", action="append", default=[], metavar="RELPATH", help="include this file from --base")
    p.add_argument("--tasks", type=Path, help="also verify passing proposals against supplied mutation tasks")
    p.add_argument("--max-tasks", type=int, default=5, help="maximum distinct mutation tasks to try per passing test")
    p.add_argument("--judge", help="optional trusted second adapter command, quoted as one argument")
    p.add_argument("--command", nargs=argparse.REMAINDER, required=True, help="generation adapter with arguments, last")
    p.set_defaults(handler=run)


class Budget(Exception):
    pass


class Abstained(Exception):
    pass


def _left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Budget("wall clock budget exhausted")
    return remaining


def _context(args, deadline):
    if args.context and not args.base:
        raise ValueError("--context requires --base")
    if not args.context:
        return {}, None

    def git(*argv):
        return subprocess.check_output(["git", "-C", str(args.path), *argv], timeout=_left(deadline),
                                       stderr=subprocess.DEVNULL).decode("utf-8")

    sha = git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").strip()
    if not re.fullmatch(r"[a-f0-9]{40,64}", sha):
        raise ValueError("unexpected base revision")
    context = {}
    total = 0
    for name in args.context:
        if not name or Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("context must be a relative file from the specified base")
        ref = f"{sha}:{name}"
        total += int(git("cat-file", "-s", ref))
        if total > 1024 * 1024:
            raise ValueError("base context exceeds 1 MiB")
        context[name] = git("cat-file", "blob", ref)
    return context, sha


def _call(command, payload, report, deadline, cap):
    calls = report["adapter_calls"]
    remaining = None if cap is None else cap - sum(call["cost_usd"] for call in calls)
    if remaining is not None and remaining <= 0:
        raise Budget("adapter allowance exhausted")
    request = json.dumps(dict(payload, schema_version=1, remaining_usd=remaining)).encode()
    record = dict(operation=payload["operation"], cost_usd=None, input_tokens=None, output_tokens=None)
    calls.append(record)
    start = time.monotonic()
    try:
        response = intent._adapter(command, request, _left(deadline))
    finally:
        record["wall_s"] = round(time.monotonic() - start, 3)
    if not isinstance(response, dict) or not isinstance(response.get("usage", {}), dict):
        raise ValueError("invalid adapter response")
    for key in ("cost_usd", "input_tokens", "output_tokens"):
        value = response.get("usage", {}).get(key)
        if value is not None:
            allowed = (float, int) if key == "cost_usd" else (int,)
            if type(value) not in allowed or not math.isfinite(value) or value < 0:
                raise ValueError("invalid adapter usage")
            record[key] = value
    if remaining is not None:
        if record["cost_usd"] is None:
            raise ValueError("metered adapter required for --max-cost-usd")
        if record["cost_usd"] > remaining + 1e-10:
            raise Budget("adapter exceeded allowance")
    return response


def _generate(args, report, deadline, request):
    for attempt in range(1, args.attempts + 1):
        report["attempts"] = attempt
        data = _call(args.command, dict(request, operation="generate", attempt=attempt),
                     report, deadline, args.max_cost_usd)
        if data.get("requirements") == []:
            raise Abstained
        try:
            files = intent._drafts(data, report["spec_sha256"])
            break
        except (ValueError, SyntaxError, RecursionError, OverflowError):
            if attempt == args.attempts:
                raise ValueError("no valid proposal after allowed attempts") from None
    for name, raw in files.items():
        with (args.out / name).open("xb") as stream:
            stream.write(raw)
    return json.loads(files["requirements.json"]), files


def _execute(args, manifest, files, report, deadline, request):
    from . import sandbox
    prefix = "dyetb_auto_" + report["run_id"]

    def isolated(argv, overlay):
        remaining = _left(deadline)
        try:
            return sandbox.run(args.path, args.image, argv + ["--budget", f"{remaining:.3f}s"],
                               remaining, files=overlay)
        except sandbox.SandboxTimeout as exc:
            raise Budget("container timed out") from exc
        except sandbox.SandboxError as exc:
            raise ValueError(f"isolated execution unavailable or failed: {exc}") from exc

    # Execute one proposal per container to prevent one draft affecting another.
    for row in manifest["requirements"]:
        name = row["test"].split("::")[0]
        manifest_name = prefix + ".json"
        single = json.dumps({"requirements": [row]}).encode()
        response = isolated(["intent", manifest_name], {name: files[row["draft"]], manifest_name: single})
        result, = response["results"]
        runs = result["runs"]
        if (result["test"] != row["test"] or result["id"] != row["id"] or len(runs) not in (1, 2)
                or (len(runs) == 1 and runs != ["budget"])
                or not all(re.fullmatch(r"passed|error|skipped|budget|assertion at line [0-9]+", run) for run in runs)
                or result["verdict"] != intent._verdict(runs)):
            raise ValueError("invalid isolated result")
        report["results"].append(dict(id=row["id"], test=row["test"], verdict=result["verdict"], runs=runs))
        if result["verdict"] == "budget":
            raise Budget("intent replay timed out")

    if args.judge:
        for row, result in zip(manifest["requirements"], report["results"]):
            if result["verdict"] != "candidate":
                continue
            query = dict(request, operation="adjudicate", expectation=row["expectation"],
                         source=files[row["draft"]].decode(), runs=result["runs"])
            judgment = _call(shlex.split(args.judge), query, report, deadline, args.max_cost_usd)
            if (judgment.get("decision") not in JUDGMENTS or not isinstance(judgment.get("reason"), str)
                    or not judgment["reason"].strip()):
                raise ValueError("invalid adjudicator response")
            result["judgment"] = {"decision": judgment["decision"], "reason": judgment["reason"]}

    if args.tasks:
        ids = tasks.all_ids(args.tasks)
        if not ids:
            raise ValueError("no tasks available")
        report["tasks_available"] = len(ids)
        for fid in ids[:args.max_tasks]:
            if not isinstance(fid, str) or not re.fullmatch("[0-9a-f]{12}", fid):
                raise ValueError("invalid mutation task ID")
            task = tasks.load(args.tasks, fid)
            if task["id"] != fid:
                raise ValueError("task ID mismatch")
            for row, result in zip(manifest["requirements"], report["results"]):
                if result["verdict"] != "passed":
                    continue
                name = row["test"].split("::")[0]
                overlay = {name: files[row["draft"]], f"{prefix}/{fid}.json": json.dumps(task)}
                response = isolated(["verify", fid, name, "--tasks", prefix], overlay)
                if response["exit"] == 3:
                    raise Budget("mutation verification timed out")
                evidence, = response["results"]
                if response["exit"] == 0:
                    if (evidence["id"] != fid or evidence["verdict"] != "verified"
                            or row["test"] not in evidence["caught_by"]):
                        raise ValueError("invalid verification evidence")
                    verdict = "verified"
                else:
                    last = (evidence.get("runs") or [{}])[-1]
                    missed = (response["exit"] == 1 and evidence.get("half") == "break"
                              and last.get("code") == "break" and last.get("failed") is False
                              and last.get("tests") == {row["test"]: "passed"})
                    verdict = "missed" if missed else "error"
                result.setdefault("mutations", []).append({"id": fid, "verdict": verdict})


def _summarize(report, code, start):
    rows, calls = report["results"], report["adapter_calls"]
    usage = {}
    for key in ("input_tokens", "output_tokens", "cost_usd"):
        total = sum(call[key] for call in calls if call[key] is not None)
        usage[key] = total if all(c[key] is not None for c in calls) and math.isfinite(total) else None
    judgments = {k: sum(r.get("judgment", {}).get("decision") == k for r in rows) for k in JUDGMENTS}
    mutations = [m for r in rows for m in r.get("mutations", [])]
    return dict(schema_version=1, version=__version__, run_id=report["run_id"], exit=code,
                status={0: "complete", 1: "complete", 2: "error", 3: "budget", 4: "partial"}[code],
                wall_s=round(time.monotonic() - start, 3), calls=len(calls), attempts=report["attempts"],
                abstained=report.get("abstained", False), proposed=report.get("proposed", 0),
                intent={k: sum(r["verdict"] == k for r in rows) for k in VERDICTS}, judgments=judgments,
                verified=sum(m["verdict"] == "verified" for m in mutations), mutation_trials=len(mutations), **usage)


def run(args):
    start = time.monotonic()
    deadline = start + args.budget
    report = dict(tool="dyetb auto-intent", run_id=uuid.uuid4().hex, adapter_calls=[], results=[], attempts=0)
    try:
        args.out.mkdir(mode=0o700, parents=True)
    except OSError:
        print("dyetb auto-intent requires a new output directory", file=sys.stderr)
        return 2
    try:
        if (not args.command or (args.judge is not None and not shlex.split(args.judge))
                or args.attempts < 1 or args.max_tasks < 1 or not args.path.is_dir()
                or not math.isfinite(args.budget) or args.budget <= 0
                or (args.max_cost_usd is not None and (not math.isfinite(args.max_cost_usd) or args.max_cost_usd <= 0))):
            raise ValueError("invalid command, project or budget")
        raw = args.spec.read_bytes()
        if not raw.strip() or len(raw) > 1024 * 1024:
            raise ValueError("provide a nonempty spec up to 1 MiB")
        context, base = _context(args, deadline)
        report.update(spec_sha256=hashlib.sha256(raw).hexdigest(), base=base, context_files=list(context))
        request = dict(spec=raw.decode(), context=context)
        manifest, files = _generate(args, report, deadline, request)
        report["proposed"] = len(manifest["requirements"])
        _execute(args, manifest, files, report, deadline, request)
        verdicts = {result["verdict"] for result in report["results"]}
        if "error" in verdicts or any(m["verdict"] == "error" for r in report["results"] for m in r.get("mutations", [])):
            code = 2
        elif verdicts.intersection({"inconsistent", "skipped"}):
            code = 4
        else:
            code = int("candidate" in verdicts)
    except Abstained:
        report["abstained"] = True
        code = 4
    except (Budget, subprocess.TimeoutExpired):
        report["error"] = "time or cost budget exceeded"
        code = 3
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError,
            subprocess.CalledProcessError) as exc:
        report["error"] = str(exc)
        code = 2
    counts = _summarize(report, code, start)
    report.update(counts)
    for name, data in (("auto-intent.json", report), ("intent-counts.json", counts)):
        with (args.out / name).open("x") as stream:
            json.dump(data, stream, indent=2, allow_nan=False)
    print(f"dyetb auto-intent {counts['status']}  candidates {counts['intent']['candidate']}  "
          f"verified mutation pairs {counts['verified']}")
    return code
