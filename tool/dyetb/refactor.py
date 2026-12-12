"""Look for brittle tests using two revisions the user has reviewed as equivalent."""
import json
from pathlib import Path
import subprocess
import sys
import time

from .attribution import _corrective, _git


def add_parser(sub):
    from .cli import parse_duration
    p = sub.add_parser("refactor", help="replay baseline tests on a reviewed behaviour-preserving refactor")
    p.add_argument("before", help="baseline commit")
    p.add_argument("after", help="reviewed refactor commit")
    p.add_argument("tests", nargs="+", help="explicit baseline pytest files relative to the repository")
    p.add_argument("--path", type=Path, default=Path("."))
    p.add_argument("--trust-history", action="store_true", help="execute both snapshots and tests on this host")
    p.add_argument("--json", type=Path)
    p.add_argument("--budget", type=parse_duration, default=300)
    p.set_defaults(handler=run)


def run(args):
    deadline = time.monotonic() + args.budget
    try:
        if not args.trust_history:
            raise ValueError("running historical test code locally requires --trust-history")
        root = args.path.resolve()
        if _git(root, deadline, "rev-parse", "--show-prefix").strip():
            raise ValueError("supply the repository root")
        before, after = (_git(root, deadline, "rev-parse", "--verify", "--end-of-options",
                              rev + "^{commit}").strip() for rev in (args.before, args.after))
        if before == after:
            raise ValueError("supply two distinct commits")
        for name in args.tests:
            p = Path(name)
            if (not name.endswith(".py") or name.startswith(("-", "@")) or not p.parts
                    or p.is_absolute() or ".." in p.parts or name != p.as_posix()):
                raise ValueError("supply project-relative Python files")
            if _git(root, deadline, "cat-file", "-t", before + ":" + name).strip() != "blob":
                raise ValueError("baseline test is not a file")
        # _corrective copies the known-passing version's files into the other
        # snapshot and requires identical node sets and two matching failures.
        result = _corrective(after, before, args.tests, root, deadline)
        failures = result.get("failed_on_parent", [])
        status = {"distinguished": "review", "passed_on_both": "stable",
                  "failed_on_fix": "baseline_failed"}.get(result["status"], "inconclusive")
        report = dict(schema_version=1, before=before, after=after, status=status,
                      tested=result.get("test_count"), brittle_candidates=failures)
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(report, indent=2) + "\n")
        print(f"Refactor {status}  {len(failures)} repeated failures")
        for node in failures:
            print(json.dumps(node))
        return {"review": 1, "stable": 0}.get(status, 4)
    except (TimeoutError, subprocess.TimeoutExpired):
        print("Refactor budget exhausted", file=sys.stderr)
        return 3
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"dyetb refactor: {exc}", file=sys.stderr)
        return 2
