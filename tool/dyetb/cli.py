"""dyetb: tests your tests."""
import argparse
import os
import re
import sys

from . import __version__


def parse_stop_before(s):
    """--stop-before: a number is minutes (6, 0.5); with a unit, as --budget (30s, 5m, 1h)."""
    if re.fullmatch(r"\s*\d+(?:\.\d+)?\s*", s):
        return float(s) * 60.0
    return parse_duration(s)


def parse_share(s):
    """--map-share: a percentage of the budget, 5 to 100 (40, 40%)."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?\s*", s)
    if not m or not 5 <= float(m.group(1)) <= 100:
        raise argparse.ArgumentTypeError("a share of the budget looks like 40 or 40%% (5 to 100)")
    return float(m.group(1)) / 100.0


def parse_duration(s):
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*", s)
    if not m:
        raise argparse.ArgumentTypeError("durations look like 90s, 2m or 1h")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2)]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dyetb", description="dyetb tests your tests. Preview release: check is the main command; keep and audit are experimental.")
    ap.add_argument("--version", action="version", version="dyetb " + __version__ + " (preview)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="break changed code on purpose; show where no test noticed")
    c.add_argument("path", nargs="?", default=".")
    c.add_argument("--base", help="git ref to compare with (default: merge base with main, else the last commit)")
    c.add_argument("--all", action="store_true", help="treat every line as changed (no history to compare with)")
    c.add_argument("--budget", type=parse_duration, default=parse_duration("2m"))
    c.add_argument("--json", dest="json_path")
    c.add_argument("--no-fork", action="store_true", help="start a new Python process for every break (slower)")
    c.add_argument("--all-tests", action="store_true", help="run every test on every break (full record; slower)")
    c.add_argument("--full", action="store_true",
                   help="map the whole suite instead of choosing tests by imports (slow on large repos)")
    c.add_argument("--coverage-data", help="optional: an existing coverage data file with per-test contexts")
    c.add_argument("--cache-dir", help="where to keep the map and screening cache (default: .dyetb/cache)")
    c.add_argument("--no-cache", action="store_true", help="do not read or write the cache")
    c.add_argument("--quiet", action="store_true", help="no progress lines on stderr")
    c.add_argument("--jobs", type=int, default=0, metavar="N",
                   help="map test files, and run the screening runs, in N worker processes at once, each in its own copy of the repo "
                        "(default: DYETB_JOBS, else the number of CPUs; 1: one at a time)")
    c.add_argument("--map-share", type=parse_share, default=None, metavar="PERCENT",
                   help="spend at most this share of the budget on the coverage map, then judge with the map so far; "
                        "lines an unmapped test file may reach are \"not judged: map incomplete\" (default 40)")
    c.add_argument("--test-timeout", type=parse_duration, default=None, metavar="SECONDS",
                   help="in the map and screening runs, stop a test that runs longer and set it aside as \"timed out\" "
                        "(seconds, or with a unit: 90s, 2m; 0: no limit; default: test_timeout in the configuration, else 120)")
    c.add_argument("--stop-before", type=parse_stop_before, default=None, metavar="MINUTES",
                   help="stop the work this long before the budget ends, so a cache save after dyetb always has time "
                        "(minutes, or with a unit: 30s, 5m; default: 2%% of the budget, 1 s to 30 s, as before)")
    c.add_argument("--tasks", dest="tasks_dir", metavar="DIR",
                   help="agent mode: write one task per finding (DIR/<id>.md and .json) for `dyetb verify`")
    c.add_argument("--tests", nargs="+", metavar="FILE",
                   help="run only these test files (the tests written for the change) against the changed lines: no coverage map, no screening "
                        "and no wider check. A survivor then means these tests do not notice; it says nothing about other tests")
    c.add_argument("--index", metavar="PATH", help="index of recorded test runs (dyetb record, dyetb merge): tests that ran the changed functions "
                   "before are tried first (default: .dyetb/index.sqlite when it is there)")
    c.add_argument("--no-index", action="store_true", help="do not use an index")
    c.add_argument("--x-lazy-screen", action="store_true", help=argparse.SUPPRESS)       # experimental, off by default
    c.add_argument("--x-ordered-widen", action="store_true", help=argparse.SUPPRESS)     # experimental, off by default
    c.add_argument("--x-no-cross-commit", action="store_true", help=argparse.SUPPRESS)   # no cross-commit cache: map changed files only

    v = sub.add_parser("verify", help="does a new test catch a finding's break? (agent mode; see dyetb check --tasks)")
    v.add_argument("finding_id", nargs="?")
    v.add_argument("test_file", nargs="?")
    v.add_argument("--all", dest="all_dir", metavar="DIR", nargs="?", const="",
                   help="verify every task in DIR (default: the --tasks folder) whose suggested test file exists")
    v.add_argument("--tasks", dest="tasks_dir", default=".dyetb/tasks", help="the task folder (default: .dyetb/tasks)")
    v.add_argument("--path", default=".", help="repo root (default: current directory)")
    v.add_argument("--budget", type=parse_duration, default=parse_duration("2m"), help="hard budget per task (default 2m)")
    v.add_argument("--json", dest="json_path")

    w = sub.add_parser("warm", help="fill the cache for later checks: map and screen every test, break nothing")
    w.add_argument("path", nargs="?", default=".")
    w.add_argument("--budget", type=parse_duration, default=parse_duration("60m"))
    w.add_argument("--json", dest="json_path")
    w.add_argument("--cache-dir", help="where to keep the map and screening cache (default: .dyetb/cache)")
    w.add_argument("--quiet", action="store_true", help="no progress lines on stderr")
    w.add_argument("--stop-before", type=parse_stop_before, default=None, metavar="MINUTES",
                   help="stop the work this long before the budget ends, so a cache save after dyetb always has time "
                        "(minutes, or with a unit: 30s, 5m; default: 10%% of the budget)")
    w.add_argument("--test-timeout", type=parse_duration, default=None, metavar="SECONDS",
                   help="stop a test that runs longer and set it aside as \"timed out\" "
                        "(seconds, or with a unit; 0: no limit; default: test_timeout in the configuration, else 120)")
    w.add_argument("--stop-after", choices=["map"], default=None,
                   help="stop when the coverage map is done, before screening, so the job can save the cache; "
                        "run dyetb warm again to screen (it reuses the map)")
    w.add_argument("--shard", metavar="K/N",
                   help="map only the K-th of N balanced parts of the test files (one matrix job each); then --merge")
    w.add_argument("--shard-seed", type=int, default=0, metavar="S",
                   help="seed for the shard split (every shard of one run must use the same; default 0)")
    w.add_argument("--defer", action="append", metavar="PATTERN",
                   help="leave test files matching PATTERN (a path or fnmatch pattern) to a later warm-up; repeatable")
    w.add_argument("--defer-slowest", type=int, default=0, metavar="N",
                   help="leave the N slowest unmapped test files (measured, else by test count) to a later warm-up")
    w.add_argument("--times-report", metavar="PATH",
                   help="also write the mapping time of every test file here (.json, else text); always in <cache>/warm/")
    w.add_argument("--merge", nargs="+", metavar="DIR",
                   help="combine the cache folders of finished shards into --cache-dir (default .dyetb/cache); maps nothing")
    w.add_argument("--jobs", type=int, default=0, metavar="N",
                   help="map test files, and run the screening runs, in N worker processes at once, each in its own copy of the repo "
                        "(default: DYETB_JOBS, else the number of CPUs; 1: one at a time)")

    k = sub.add_parser("keep", help="(experimental) keep a new test only if it catches a break no existing test catches")
    k.add_argument("test_file")
    k.add_argument("--path", default=".", help="repo root (default: current directory)")
    k.add_argument("--budget", type=parse_duration, default=parse_duration("5m"))
    k.add_argument("--max-breaks", type=int, default=400)
    k.add_argument("--runs", type=int, default=5, help="passing runs required on the real code (default 5)")
    k.add_argument("--json", dest="json_path")
    k.add_argument("--no-fork", action="store_true")
    k.add_argument("--model-cmd", help="optional: command that answers dyetb's model requests (off by default)")
    k.add_argument("--concern", default="", help="model mode: what kind of fault to simulate")

    h = sub.add_parser("hook", help="(experimental) coding-agent hook: protect existing files, run keep on new tests")
    h.add_argument("which", choices=["pre", "post", "settings"])

    pr = sub.add_parser("protect", help="opt-in: make existing .py files read-only (undo with --undo)")
    pr.add_argument("path", nargs="?", default=".")
    pr.add_argument("--undo", action="store_true", help="restore the permissions dyetb protect changed")

    au = sub.add_parser("audit", help="(experimental) the whole suite within a budget: findings only, never a score")
    au.add_argument("path", nargs="?", default=".")
    au.add_argument("--budget", type=parse_duration, default=parse_duration("10m"))
    au.add_argument("--json", dest="json_path")
    au.add_argument("--sample", dest="sample", action="store_const", const=True, default=None,
                    help="always sample (default: sample only when the whole suite does not fit the budget)")
    au.add_argument("--no-sample", dest="sample", action="store_const", const=False)
    au.add_argument("--quiet", action="store_true", help="no progress lines on stderr")

    m = sub.add_parser("mark", help="mark a finding (feeds the filter)")
    m.add_argument("id")
    m.add_argument("mark", choices=["not-useful", "useful"])
    m.add_argument("--reason", default="")
    m.add_argument("--path", default=".")

    from . import attribution, autointent, evidence, intent, matrix, observe, reconcile, refactor, replay, review, suite, warmstatus
    for module in (observe, intent, review, reconcile, replay, attribution, matrix, suite, autointent, evidence, refactor, warmstatus):
        module.add_parser(sub)
    from .ti import commands as ti_commands
    ti_commands.add_parsers(sub)

    argv = list(sys.argv[1:] if argv is None else argv)
    tail = []
    if argv[:1] == ["record"] and "--" in argv:      # everything after -- is the test command, as given
        i = argv.index("--")
        argv, tail = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    if tail:
        a.command = tail
    try:
        return _dispatch(a)
    except KeyboardInterrupt:
        raise
    except Exception as e:  # noqa: BLE001  (a plain message and the kept logs, not only a traceback)
        from .config import ConfigError
        if isinstance(e, ConfigError):      # a configuration that cannot be used: say which key and why
            print("dyetb could not run: %s" % e, file=sys.stderr)
            return 2
        logs = getattr(e, "dyetb_logs", None)
        print("dyetb stopped with an internal error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        if logs:
            print("  Logs of this run, with the traceback, are kept in %s." % logs, file=sys.stderr)
        else:
            import traceback
            traceback.print_exc()
        return 2


def _dispatch(a):
    if hasattr(a, "handler"):
        return a.handler(a)
    if a.cmd == "check":
        from .check import run_check
        if a.tests and (a.full or a.coverage_data):
            print("dyetb could not run: --tests cannot be combined with --full or --coverage-data", file=sys.stderr)
            return 2
        return run_check(a.path, base=a.base, all_lines=a.all, budget_s=a.budget, json_path=a.json_path,
                         use_fork=not a.no_fork, stop_first=not a.all_tests, full=a.full,
                         cache_dir=a.cache_dir, use_cache=not a.no_cache, coverage_data=a.coverage_data,
                         quiet=a.quiet, lazy_screen=a.x_lazy_screen, cross_commit=not a.x_no_cross_commit, ordered_widen=a.x_ordered_widen,
                         tasks_dir=a.tasks_dir, jobs=a.jobs, stop_before_s=a.stop_before, map_share=a.map_share,
                         test_timeout=a.test_timeout, index=a.index, use_index=not a.no_index, tests=a.tests)
    if a.cmd == "verify":
        from .verify import run_verify
        if a.all_dir is not None:
            if a.finding_id or a.test_file:
                print("dyetb could not run: use either --all DIR or FINDING_ID TEST_FILE", file=sys.stderr)
                return 2
            return run_verify(a.path, tasks_dir=a.all_dir or a.tasks_dir, budget_s=a.budget, json_path=a.json_path, all_=True)
        if not (a.finding_id and a.test_file):
            print("dyetb could not run: dyetb verify FINDING_ID TEST_FILE (or --all DIR)", file=sys.stderr)
            return 2
        return run_verify(a.path, a.finding_id, a.test_file, tasks_dir=a.tasks_dir, budget_s=a.budget, json_path=a.json_path)
    if a.cmd == "warm":
        from .check import run_check
        from .warmshard import parse_shard, run_merge
        if a.merge:
            if a.shard:
                print("dyetb could not run: use either --shard or --merge", file=sys.stderr)
                return 2
            return run_merge(a.merge, a.cache_dir or os.path.join(os.path.abspath(a.path), ".dyetb", "cache"))
        try:
            shard = parse_shard(a.shard) if a.shard else None
        except ValueError as e:
            print("dyetb could not run: %s" % e, file=sys.stderr)
            return 2
        return run_check(a.path, budget_s=a.budget, json_path=a.json_path, cache_dir=a.cache_dir, quiet=a.quiet, warm=True,
                         jobs=a.jobs, shard=shard, shard_seed=a.shard_seed, defer=a.defer, defer_slowest=a.defer_slowest,
                         times_report=a.times_report, stop_before_s=a.stop_before, stop_after=a.stop_after,
                         test_timeout=a.test_timeout)
    if a.cmd == "keep":
        from .keep import run_keep
        model = None
        if a.model_cmd:
            from .model import ModelCommand
            model = ModelCommand(a.model_cmd, concern=a.concern)
        return run_keep(a.path, a.test_file, budget_s=a.budget, json_path=a.json_path, max_breaks=a.max_breaks,
                        model=model, use_fork=not a.no_fork, runs=a.runs)
    if a.cmd == "audit":
        from .audit import run_audit
        return run_audit(a.path, budget_s=a.budget, json_path=a.json_path, sample=a.sample, quiet=a.quiet)
    if a.cmd == "hook":
        from .hook import main as hook_main
        return hook_main(a.which)
    if a.cmd == "protect":
        from .hook import protect, undo
        if a.undo:
            print("restored permissions on %d files" % undo(a.path))
        else:
            print("made %d files read-only (undo: dyetb protect --undo)" % protect(a.path))
        return 0
    if a.cmd == "mark":
        from . import marks
        rec = marks.add(a.path, a.id, a.mark, a.reason)
        print("marked %s %s (stored in .dyetb/marks.jsonl)" % (rec["id"], rec["mark"]))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
