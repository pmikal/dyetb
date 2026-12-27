"""pytest plugin used inside every dyetb run. Loaded with `-p dyetb.plugin`; configured by env vars.

DYETB_RESULTS   path: write {nodeid: {"outcome", "duration"}} here at the end of the session
DYETB_SELECT    path: file with one node id per line; every other collected test is deselected
DYETB_COV_DATA  path: start coverage.py before conftests load, one context per test node id
DYETB_COV_INCLUDE  os.pathsep-separated file paths to measure (only these files)
DYETB_ORDER     "1": run the selected tests in the order of the DYETB_SELECT file
DYETB_STREAM    path: append each test's node id as it finishes (survives a stopped run)
DYETB_TEST_TIMEOUT  seconds: a test (setup, call and teardown) that runs longer is stopped and recorded as
                "timed out". First an alarm interrupts it (the session goes on); if it is still running
                HARD_GRACE seconds later (it caught the interrupt, or is stuck where no signal reaches), the
                results so far and the coverage are written and the process ends: dyetb runs the rest
                again without that test (workspace.py).
DYETB_ONLY_FILES  path: file with one test file per line (from the repo root); collection skips every
                other test file and every folder holding none of them. The repo's own configuration
                (testpaths, python_files, norecursedirs, collect_ignore) still decides the rest.

Per-test coverage contexts are the same mechanism as the isolation instrument
(dyetb_isolation/plugin.py: coverage switch_context per node id), reimplemented without
the audit hooks.
"""
import json
import os
import signal
import sys
import threading
import time

import pytest

_STATE = {"cov": None, "reports": {}, "dur": {}, "selected": None, "missing": [], "collected": [], "rid": None,
          "rootdir": None, "inifile": None, "ctx": [""], "shared": {}, "items": [], "failed": {}, "timed_out": []}
HARD_GRACE = 10.0
_TO = {"nid": None, "hard": None, "lock": threading.Lock(), "watch": None, "session": None}


class TestTimedOut(BaseException):
    """Raised in a test that ran past DYETB_TEST_TIMEOUT. A BaseException, so `except Exception` in the test
    does not swallow it; pytest records the test as failed and goes on (dyetb names it "timed out")."""


def _limit():
    try:
        return float(os.environ.get("DYETB_TEST_TIMEOUT") or 0)
    except ValueError:
        return 0.0


def _on_alarm(signum, frame):
    nid = _TO["nid"]
    if nid is not None and nid not in _STATE["timed_out"]:
        _STATE["timed_out"].append(nid)
    raise TestTimedOut("dyetb: the test ran longer than %g s (DYETB_TEST_TIMEOUT)" % _limit())


def _watch():
    """The hard stop: a test still running HARD_GRACE s after its alarm. Writes what the session has (that test
    "timed out", with hard_timeout naming it) and ends the process."""
    while True:
        time.sleep(0.5)
        with _TO["lock"]:
            nid, hard = _TO["nid"], _TO["hard"]
            if nid is None or hard is None or time.monotonic() < hard:
                continue
            if nid not in _STATE["timed_out"]:
                _STATE["timed_out"].append(nid)
            try:
                _write_results(_TO["session"], 1, hard_timeout=nid)
                cov = _STATE["cov"]
                if cov is not None:
                    cov.save()
            finally:
                os._exit(1)

# Code that runs on behalf of many tests, outside any one test's own
# run, gets a shared coverage context, later credited to every test it serves:
#   "@collect:<test file>"                         import of a test file at collection: its tests
#   "@fixture:<scope>:<argname>:<where defined>"   setup of a fixture of wider scope than a function:
#                                                  every selected test that uses that fixture
# Without this, coverage credits such lines to whichever test happened to run them first (or to none).
SHARED = "@"


def _rid(nodeid):
    """Test ids relative to dyetb's copy of the repo (DYETB_REPO_ROOT; else the folder pytest was
    started in), not to pytest's rootdir. In a monorepo pytest takes its rootdir from the subproject's
    own configuration, so its ids lack the subproject's folder, and a configured test root may start
    pytest in a folder of its own; dyetb names every file from the repo root."""
    f = _STATE["rid"]
    return f(nodeid) if f else nodeid


def _set_rid(config):
    try:
        root, inv = str(config.rootpath), os.environ.get("DYETB_REPO_ROOT") or str(config.invocation_params.dir)
        _STATE["rootdir"] = root
        _STATE["inifile"] = str(config.inipath) if config.inipath else None
    except AttributeError:     # pytest < 6.1
        return
    root, inv = os.path.realpath(root), os.path.realpath(inv)
    if root == inv:
        return

    def fn(nodeid):
        f, sep, rest = nodeid.partition("::")
        return os.path.relpath(os.path.join(root, f), inv).replace(os.sep, "/") + sep + rest
    _STATE["rid"] = fn


def _start_cov():
    data = os.environ.get("DYETB_COV_DATA")
    if not data or _STATE["cov"] is not None:
        return
    # Per-test contexts need a tracer that records a line again for every test. coverage's
    # sys.monitoring core (the default from Python 3.14) records each line once per process,
    # so every line would be credited only to the first test that ran it. Force the C tracer.
    os.environ["COVERAGE_CORE"] = "ctrace"
    import coverage
    inc = os.environ.get("DYETB_COV_INCLUDE", "")
    if inc.startswith("@"):     # a long list is passed in a file (the cross-commit map measures every source file)
        with open(inc[1:]) as fh:
            inc = os.pathsep.join(fh.read().split("\n"))
    include = [p for p in inc.split(os.pathsep) if p]
    cov = coverage.Coverage(data_file=data, include=include or None, branch=False,
                            config_file=False, data_suffix=False)
    cov.start()
    _STATE["cov"] = cov


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config, parser, args):
    _start_cov()


def pytest_configure(config):
    _start_cov()
    _set_rid(config)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    path = os.environ.get("DYETB_SELECT")
    seed = os.environ.get("DYETB_SHUFFLE_FILES")
    if seed and not path:    # audit's timing run: test files in a seeded order, each file's tests in order
        import random
        files = []
        for it in items:
            f = _rid(it.nodeid).split("::", 1)[0]
            if f not in files:
                files.append(f)
        random.Random(seed).shuffle(files)
        rank = {f: i for i, f in enumerate(files)}
        items.sort(key=lambda it: rank[_rid(it.nodeid).split("::", 1)[0]])    # stable: order inside a file kept
    if not path:
        _STATE["collected"] = [_rid(it.nodeid) for it in items]
        _STATE["items"] = [(_rid(it.nodeid), tuple(getattr(it, "fixturenames", ()))) for it in items]
        return
    with open(path) as fh:
        order = [ln.rstrip("\n") for ln in fh if ln.strip()]
    wanted = set(order)
    keep, drop = [], []
    for it in items:
        (keep if _rid(it.nodeid) in wanted else drop).append(it)
    if os.environ.get("DYETB_ORDER") == "1":   # run in the order given (fastest first)
        rank = {n: i for i, n in enumerate(order)}
        keep.sort(key=lambda it: rank[_rid(it.nodeid)])
    found = {_rid(it.nodeid) for it in keep}
    _STATE["collected"] = [_rid(it.nodeid) for it in keep]
    _STATE["missing"] = sorted(wanted - found)
    _STATE["items"] = [(_rid(it.nodeid), tuple(getattr(it, "fixturenames", ()))) for it in keep]
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    cov = _STATE["cov"]
    if os.environ.get("DYETB_COV_NO_CONTEXT") == "1":   # measurement only: one plain coverage run
        cov = None
    nid = _rid(item.nodeid)
    _STATE["ctx"].append(nid)
    if cov is not None:
        cov.switch_context(nid)
    t0 = time.perf_counter()
    limit, old = _limit(), None
    if limit > 0 and threading.current_thread() is threading.main_thread():
        old = signal.signal(signal.SIGALRM, _on_alarm)
        with _TO["lock"]:
            _TO["nid"], _TO["hard"] = nid, time.monotonic() + limit + HARD_GRACE
            _TO["session"] = item.session
            if _TO["watch"] is None:
                _TO["watch"] = threading.Thread(target=_watch, daemon=True)
                _TO["watch"].start()
        signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        yield
    finally:
        if old is not None:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
            with _TO["lock"]:
                _TO["nid"] = _TO["hard"] = None
        _STATE["dur"][nid] = time.perf_counter() - t0
        _STATE["ctx"].pop()
        if cov is not None:
            cov.switch_context(_STATE["ctx"][-1])


def _shared(label, kind, data):
    """Context manager body for a shared context (see SHARED)."""
    cov = _STATE["cov"]
    if cov is None or os.environ.get("DYETB_COV_NO_CONTEXT") == "1":
        return None
    _STATE["shared"].setdefault(label, (kind, data))
    _STATE["ctx"].append(label)
    cov.switch_context(label)
    return cov


def _unshared(cov):
    if cov is not None:
        _STATE["ctx"].pop()
        cov.switch_context(_STATE["ctx"][-1])


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    cov = None
    if fixturedef.scope != "function":
        base = getattr(fixturedef, "baseid", "") or ""
        cov = _shared("%sfixture:%s:%s:%s" % (SHARED, fixturedef.scope, fixturedef.argname, _rid(base) if base else ""),
                      "fixture", (fixturedef.argname, _rid(base) if base else ""))
    try:
        yield
    finally:
        _unshared(cov)


_ONLY = {}


def _only():
    """(files, folders) from DYETB_ONLY_FILES, read once; None when not set."""
    path = os.environ.get("DYETB_ONLY_FILES")
    if not path:
        return None
    if path not in _ONLY:
        with open(path) as fh:
            files = {ln.strip() for ln in fh if ln.strip()}
        dirs = {""}
        for f in files:
            parts = f.split("/")
            for i in range(1, len(parts)):
                dirs.add("/".join(parts[:i]))
        _ONLY[path] = (files, dirs)
    return _ONLY[path]


def pytest_ignore_collect(collection_path, config):
    """With DYETB_ONLY_FILES: skip test files not listed and folders holding none (package
    __init__.py and conftest.py files are left to pytest)."""
    got = _only()
    if got is None:
        return None
    files, dirs = got
    root = os.environ.get("DYETB_REPO_ROOT") or str(config.rootpath)
    rel = os.path.relpath(str(collection_path), root).replace(os.sep, "/")
    if rel.startswith(".."):
        return None
    if os.path.isdir(str(collection_path)):
        return None if (rel in dirs or rel == ".") else True
    name = os.path.basename(rel)
    if not name.endswith(".py") or name in ("__init__.py", "conftest.py"):
        return None
    return None if rel in files else True


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    cov = None
    if isinstance(collector, pytest.Module):
        f = _rid(collector.nodeid)
        cov = _shared("%scollect:%s" % (SHARED, f), "collect", f)
    try:
        yield
    finally:
        _unshared(cov)


def pytest_collectreport(report):
    """A test file (or folder) pytest could not collect, with the reason, so dyetb can say why it
    was left out instead of dropping it silently."""
    if report.failed:
        _STATE["failed"][_rid(report.nodeid or ".").split("::", 1)[0]] = _why(str(report.longrepr))


def _why(text):
    if "import file mismatch" in text:
        return ("import file mismatch: another test file with the same name was imported first "
                "(no __init__.py, collected in the same pytest run)")
    err = [ln[1:].strip() for ln in text.splitlines() if ln.startswith("E ") and ln[1:].strip()]
    last = err[-1] if err else next((ln.strip() for ln in reversed(text.splitlines()) if ln.strip()), "")
    return last[:300] or "collection error"


def pytest_runtest_logreport(report):
    nid = _rid(report.nodeid)
    _STATE["reports"].setdefault(nid, []).append(report)
    stream = os.environ.get("DYETB_STREAM")   # one line per finished test, for runs that may be stopped
    if stream and report.when == "teardown":
        with open(stream, "a") as fh:
            fh.write(nid + "\n")


def _outcome(reports):
    phases = {r.when: r for r in reports}
    s, c, t = phases.get("setup"), phases.get("call"), phases.get("teardown")
    if any(r.when == "call" and r.failed and not hasattr(r, "wasxfail") for r in reports):
        return "failed"     # a failed subtest has a report of its own; the one of the whole test, after it, can say "passed"
    if any(r.skipped and not hasattr(r, "wasxfail") for r in reports):
        return "skipped"
    if s is not None and s.failed:
        return "error"
    if c is not None:
        if hasattr(c, "wasxfail"):
            return "xfailed" if c.skipped else "xpassed"
        if c.failed:
            return "failed"
    if t is not None and t.failed:
        return "error"
    return "passed" if c is not None else "error"


def pytest_sessionfinish(session, exitstatus):
    with _TO["lock"]:
        _write_results(session, exitstatus)


def _write_results(session, exitstatus, hard_timeout=None):
    path = os.environ.get("DYETB_RESULTS")
    if not path:
        return
    tests = {nid: {"outcome": _outcome(reps), "duration": round(_STATE["dur"].get(nid, 0.0), 4)}
             for nid, reps in list(_STATE["reports"].items())}
    for nid in _STATE["timed_out"]:
        tests[nid] = {"outcome": "timed out", "duration": round(max(_STATE["dur"].get(nid, 0.0), _limit()), 4)}
    out = {"tests": tests, "timed_out": list(_STATE["timed_out"]), "hard_timeout": hard_timeout,
           "missing": _STATE["missing"], "exitstatus": int(exitstatus), "collected": _STATE["collected"],
           "rootdir": _STATE["rootdir"], "inifile": _STATE["inifile"], "shared": _shared_users(),
           "collect_errors": int(getattr(session, "testsfailed", 0)) if exitstatus == 2 and session is not None else 0,
           "collect_failed": _STATE["failed"],
           "modules": {n: getattr(m, "__file__", None) for n, m in list(sys.modules.items())
                       if getattr(m, "__file__", None)}}
    # written under another name, then renamed: a run killed at its time limit leaves the whole file or none
    tmp = path + ".part"
    with open(tmp, "w") as fh:
        json.dump(out, fh)
    os.replace(tmp, path)


def _shared_users():
    """{shared context: [test ids it serves]} for the shared contexts seen in this run."""
    out = {}
    for label, (kind, data) in _STATE["shared"].items():
        if kind == "collect":
            out[label] = [n for n, _ in _STATE["items"] if n.split("::", 1)[0] == data]
        else:
            arg, where = data
            scope_dir = where.split("::", 1)[0]
            under = lambda n: not scope_dir or n.split("::", 1)[0] == scope_dir or n.startswith(scope_dir.rstrip("/") + "/")
            out[label] = [n for n, fx in _STATE["items"] if arg in fx and under(n)]
    return out


def pytest_unconfigure(config):
    cov = _STATE["cov"]
    if cov is not None:
        cov.stop()
        cov.save()
        _STATE["cov"] = None
