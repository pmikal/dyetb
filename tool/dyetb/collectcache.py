"""Test collection, cached per test file, so a new commit collects only the test files it touches.

`pytest --collect-only` over a large suite takes minutes, and before this every new commit ran it
whole. Now each test file's collected test ids are kept in the cross-commit cache, valid while
its own key (the file, the conftest.py files over it, the config files: xcache.file_key) and the
content of the modules it imports and their packages (xcache.import_deps) are unchanged. A new commit collects
only the test files that are new or whose entry is no longer valid, in one pytest run that skips
every other test file (DYETB_ONLY_FILES, plugin.py), so the repo's own configuration (testpaths,
python_files, norecursedirs, collect_ignore) still decides what is collected.
Not kept: a test file that failed to collect (it is collected again next time).
Falls back to a full collection when there is no earlier one, when more than half the test files
changed, or when the repo collects test files not named test_*.py or *_test.py (then a new file
could be one dyetb does not know to look at).
"""
import os
import tempfile

from .gitdiff import is_test_path

MAX_SHARE = 0.5


def named_tests(graph):
    return {f for f in graph.files if is_test_path(f) and os.path.basename(f) != "conftest.py"
            and (os.path.basename(f).startswith("test") or f.endswith("_test.py"))}


def _blocked(f, failed):
    parts = f.split("/")
    return any(("/".join(parts[:i]) or ".") in failed for i in range(len(parts), -1, -1))


def _put(xc, f, ids):
    xc._put("col", xc.file_key(f), {"ids": ids, "deps": {d: xc.sha(d) for d in sorted(xc.import_deps(f))}})
    # deps: the modules the test file imports and their packages. A source change deeper down that
    # breaks the file's import is seen when the file is mapped or run (its map entry is invalid then).


def _valid(xc, f):
    e = xc._get("col", xc.file_key(f))
    if e is None or any(xc.sha(d) != h for d, h in e.get("deps", {}).items()):
        return None
    return e


def _by_file(ids):
    by = {}
    for n in ids:
        by.setdefault(n.split("::", 1)[0], []).append(n)
    return by


def store(xc, graph, got):
    """Keep a full collection's result per test file."""
    if not xc.on:
        return
    named = named_tests(graph)
    by = _by_file(got["collected"])
    failed = got.get("failed") or {}
    known = named | set(by)
    for f in sorted(known):
        if not _blocked(f, failed):
            _put(xc, f, by.get(f, []))
    xc._put("colx", "index", {"known": sorted(known), "custom": any(f not in named for f in by), "wall": got.get("wall")})


def incremental(ws, xc, graph, timeout):
    """(got, info, run): got as a full collection gives it ({"collected", "failed"}), or None when a
    full collection is needed (info says why). run: the pytest run, when one ran and did not finish."""
    idx = xc._get("colx", "index") if xc.on else None
    if not idx:
        return None, {"mode": "full", "why": "no earlier collection in the cache"}, None
    if idx.get("custom"):
        return None, {"mode": "full", "why": "the repo collects test files not named test_*.py or *_test.py"}, None
    consider = {f for f in idx.get("known", []) if os.path.exists(ws.path(f))} | named_tests(graph)
    have, todo = {}, []
    for f in sorted(consider):
        e = _valid(xc, f)
        if e is None:
            todo.append(f)
        else:
            have[f] = e["ids"]
    info = {"mode": "per test file", "test_files": len(consider), "from_cache": len(have), "collected_now": len(todo)}
    if consider and len(todo) > MAX_SHARE * len(consider):
        return None, {"mode": "full", "why": "%d of %d test files are new or changed" % (len(todo), len(consider))}, None
    collected = [n for f in sorted(have) for n in have[f]]
    failed = {}
    if todo:
        fd, lst = tempfile.mkstemp(prefix="only-", suffix=".txt", dir=ws.tmp)
        with os.fdopen(fd, "w") as fh:
            fh.write("\n".join(todo) + "\n")
        ws.only_files = lst
        try:
            run = ws.run_pytest(extra=("--collect-only",), fresh=True, timeout=timeout)
        finally:
            ws.only_files = None
        if run.timed_out or run.crashed or run.internal_error or run.returncode == 4:
            return None, dict(info, mode="full", why="the collection of the changed test files did not finish"), run
        failed = dict(run.collect_failed)
        by = _by_file(run.collected)
        for f in todo:
            if not _blocked(f, failed):
                _put(xc, f, by.get(f, []))
        collected += run.collected
    xc._put("colx", "index", {"known": sorted(consider), "custom": False, "wall": idx.get("wall")})
    # wall: the last full collection's time (the cold estimate uses it as the cost of importing every test file)
    return {"collected": collected, "failed": failed, "wall": idx.get("wall")}, info, None
