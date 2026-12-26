"""Setup for `dyetb check` under a hard budget.

 - Progress: every phase is printed to stderr as it starts, with the elapsed time.
 - The coverage map is built in batches of test files, each batch cached, so a run stopped by the
   budget leaves its finished batches for the next run.
 - Flaky screening is cached too, keyed by the exact tests screened.
 - Cache key ("state"): dyetb version, Python, installed packages, and the content of every .py
   file and pytest configuration file in the repo. Same commit and same working tree = same state.
   Any edit to any of these files makes a new state (so nothing stale is ever reused).
 - An existing coverage data file with per-test contexts (--coverage-data) can stand in for the
   map. dyetb cannot tell which commit it was made on, so the screening runs (which record coverage
   again) decide: a test counts as running a line only if the screening runs confirm it.
"""
import hashlib
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import CACHE_FORMAT, __version__
from .covmap import CovMap, credit_collect, read_lines
from .workspace import IGNORE_DIRS, default_jobs

CONFIG_FILES = ("pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini")


class Progress:
    """detail (dyetb warm): also print when each phase ends, and progress inside the long phases."""
    def __init__(self, t0, stream=None, quiet=False, detail=False):
        self.t0, self.stream, self.quiet, self.detail = t0, stream or sys.stderr, quiet, detail
        self.phases = []

    def elapsed(self):
        return time.perf_counter() - self.t0

    def phase(self, name, detail=""):
        e = self.elapsed()
        self.phases.append({"phase": name, "start_s": round(e, 2)})
        if getattr(self, "on_phase", None) is not None:
            self.on_phase(name)
        if not self.quiet:
            print("dyetb [%6.1fs] %s%s" % (e, name, (": " + detail) if detail else ""), file=self.stream, flush=True)

    def note(self, msg):
        if not self.quiet:
            print("dyetb [%6.1fs]   %s" % (self.elapsed(), msg), file=self.stream, flush=True)

    def end(self, name, detail=""):
        """The end of a phase, with the time it took (printed only with detail)."""
        e = self.elapsed()
        start = next((p["start_s"] for p in reversed(self.phases) if p["phase"] == name), None)
        for p in reversed(self.phases):
            if p["phase"] == name and "end_s" not in p:
                p["end_s"] = round(e, 2)
                break
        if self.detail and not self.quiet:
            took = "" if start is None else " in %.1fs" % (e - start)
            print("dyetb [%6.1fs] %s: done%s%s" % (e, name, took, (": " + detail) if detail else ""),
                  file=self.stream, flush=True)


class Meter:
    """Progress inside a long phase: a line at every 5% of `total` and at least every 2 minutes
    (printed only with Progress.detail)."""
    STEP, EVERY = 0.05, 120.0

    def __init__(self, progress, label, total, unit, done=0):
        self.pg, self.label, self.total, self.unit = progress, label, max(0, total), unit
        self.done = done
        self.last_t = time.perf_counter()
        self.next = self._next(done)
        self._lock = threading.Lock()

    def _next(self, done):
        if not self.total:
            return 1.0
        return (int(done / self.total / self.STEP + 1e-9) + 1) * self.STEP

    def update(self, done, force=False):
        with self._lock:
            self._update(done, force)

    def _update(self, done, force):
        done = min(max(done, self.done), self.total)
        self.done = done
        now = time.perf_counter()
        frac = done / self.total if self.total else 1.0
        if force or frac >= self.next - 1e-9 or now - self.last_t >= self.EVERY:
            self.last_t = now
            self.next = self._next(done)
            if self.pg.detail:
                self.pg.note("%s: %d of %d %s done (%d%%)" % (self.label, done, self.total, self.unit, int(100 * frac)))


def state_key(root):
    from .xcache import _dist_lines, key_prefix      # no dyetb version in the key (xcache.py)
    h = hashlib.sha256()
    h.update(key_prefix().encode())
    h.update("\n".join(_dist_lines()).encode())
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and d != ".dyetb" and not d.startswith("."))
        for f in sorted(files):
            if f.endswith(".py") or f in CONFIG_FILES:
                p = os.path.join(dirpath, f)
                h.update(os.path.relpath(p, root).encode() + b"\0")
                try:
                    with open(p, "rb") as fh:
                        h.update(hashlib.sha256(fh.read()).digest())
                except OSError:
                    pass
    return h.hexdigest()[:24]


class Cache:
    def __init__(self, cache_dir, key, enabled=True):
        self.dir = os.path.join(cache_dir, key) if (cache_dir and enabled) else None
        self.hits = self.misses = 0

    def _path(self, kind, parts):
        d = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:24]
        return os.path.join(self.dir, "%s-%s.json" % (kind, d))

    def get(self, kind, parts):
        if not self.dir:
            return None
        p = self._path(kind, parts)
        if os.path.exists(p):
            try:
                with open(p) as fh:
                    self.hits += 1
                    return json.load(fh)
            except (OSError, ValueError):
                pass
        self.misses += 1
        return None

    def peek(self, kind, parts):
        """Like get, without counting a hit or a miss (partial results)."""
        if not self.dir:
            return None
        try:
            with open(self._path(kind, parts)) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def put(self, kind, parts, value):
        if not self.dir:
            return
        os.makedirs(self.dir, exist_ok=True)
        p = self._path(kind, parts)
        tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())     # writers in parallel never share one
        with open(tmp, "w") as fh:
            json.dump(value, fh)
        os.replace(tmp, p)


COPY = "@dyetb-copy@"


def mods_out(ws, mods):
    """Module paths inside the copy are stored relative to it: each run has a new copy."""
    root = os.path.realpath(ws.root)
    return {n: (COPY + os.path.realpath(f)[len(root):] if f and os.path.realpath(f).startswith(root + os.sep) else f)
            for n, f in mods.items()}


def mods_in(ws, mods):
    return {n: (ws.root + f[len(COPY):] if f and f.startswith(COPY) else f) for n, f in mods.items()}


MAX_BATCH = 20     # test files in one pytest run of the map: a run the budget cuts short loses at most this many


def _batches(files, n_batches):
    n_batches = max(n_batches, -(-len(files) // MAX_BATCH))
    size = max(1, -(-len(files) // n_batches))
    return [files[i:i + size] for i in range(0, len(files), size)]


def map_digest(cm):
    """A digest of what a map says to a check: which tests run which lines (import-time lines already
    credited), test outcomes, and lines run only at import; no timings. Equal maps have equal digests,
    however they were built (one worker or several, in one run or resumed). Which test file's
    collection first imported a module depends on how files were batched, so that bookkeeping
    (cm.collect) is left out: it only feeds the crediting, which is already in `lines`."""
    obj = {"clean": {n: v.get("outcome") for n, v in cm.clean.items()},
           "lines": {r: {str(k): sorted(v) for k, v in per.items()} for r, per in cm.lines.items() if per},
           "import_only": {r: sorted(v) for r, v in cm.import_only.items() if v}}
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def run_batches(ws, todo, run_one, progress=None):
    """Run run_one(w, i) for each batch index in `todo`, on up to ws.jobs worker processes at once
    (default: the CPUs), each worker in its own copy of the repo (Workspace.clone), so tests that
    write files in the repo do not meet. Batches start in the order given. run_one returns its
    result, or None when the budget had no time for it, or ("timed out",) when it was cut short; after
    a cut no further batch starts. Returns {i: result}. With one job (or one batch) everything
    runs in order in ws itself, as before."""
    jobs = min(ws.jobs or default_jobs(), len(todo))
    out = {}
    if jobs <= 1:
        for i in todo:
            r = run_one(ws, i)
            out[i] = r
            if r is None or isinstance(r, tuple):
                break
        return out
    pool_ws = ws.__dict__.setdefault("_workers", [])     # clones, kept for later maps of this run
    lock, stop = threading.Lock(), threading.Event()
    made = [len(pool_ws)]       # worker numbers given out, including clones still being copied

    def take():
        # the main copy is worker 0; a clone is made the first time one more is needed. The copy is
        # made outside the lock, so the workers' copies are made at the same time, not one after another
        with lock:
            if not ws.__dict__.get("_main_busy"):
                ws._main_busy = True
                return ws
            for x in pool_ws:
                if not x._busy:
                    x._busy = True
                    return x
            made[0] += 1
            k = made[0]
        w = ws.clone(k)
        w._busy = True
        with lock:
            pool_ws.append(w)
        return w

    def give(w):
        with lock:
            if w is ws:
                ws._main_busy = False
            else:
                w._busy = False

    def task(i):
        if stop.is_set():
            return
        w = take()
        try:
            r = run_one(w, i)
        except BaseException:      # this batch failed (a full disk, memory): no further batch starts
            stop.set()
            raise
        finally:
            give(w)
        out[i] = r
        if r is None or isinstance(r, tuple):
            stop.set()

    if progress is not None:
        progress.note("running %d batches on %d worker processes, each in its own copy of the repo" % (len(todo), jobs))
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for f in [ex.submit(task, i) for i in todo]:
            f.result()
    return out


def map_files(ws, test_files, measured, deadline, cache, progress, label="coverage map", n_batches=8, xc=None):
    """Coverage map of the tests in `test_files` (in the given order), measuring `measured`.
    Returns (CovMap, info). info["complete"] is False if the budget ended first.
    xc: the cross-commit cache (xcache.py); with it, only test files without a valid entry are run."""
    xc = xc if xc is not None else getattr(cache, "xc", None)
    if xc is not None and xc.on and test_files is not None:
        return _map_files_xc(ws, test_files, measured, deadline, progress, label, n_batches, xc)
    clean, lines, imp, meas, modules, coll = {}, {}, {}, {}, {}, {}
    info = {"test_files": len(test_files) if test_files is not None else "all", "files_mapped": 0, "batches": 0, "from_cache": 0, "complete": True,
            "wall_s": 0.0, "timed_out_batch": None}
    t0 = time.perf_counter()
    startup = []
    # None = the whole suite in one run, with the repo's own test paths (`--full`)
    batches = [None] if test_files is None else (_batches(list(test_files), n_batches) if test_files else [])
    cached, todo = {}, []
    for i, batch in enumerate(batches):
        got = cache.get("map", {"files": batch, "measured": sorted(measured)})
        if got is None:
            todo.append(i)
        else:
            cached[i] = got

    def run_one(w, i):
        batch = batches[i]
        left = deadline - time.perf_counter()
        if left <= 1:
            return None
        progress.note("%s: batch %d of %d (%s test files)" % (label, i + 1, len(batches), len(batch) if batch else "all"))
        data = os.path.join(w.tmp, "map-%s-%d.data" % (label.replace(" ", "-"), i))
        run = w.run_pytest(files=batch, timeout=left, cov_data=data, cov_include=[w.path(r) for r in measured], per_test=True)
        if run.timed_out:
            return ("timed out",)
        bc = {}
        bl, bi, bm = read_lines(w, data, list(measured), shared=run.shared, collect_out=bc)
        dur = sum(t.get("duration", 0.0) for t in run.tests.values())
        got = {"clean": run.tests, "lines": {r: {str(k): sorted(v) for k, v in per.items()} for r, per in bl.items()},
               "collect": {r: {str(k): sorted(v) for k, v in per.items()} for r, per in bc.items()},
               "import_only": {r: sorted(v) for r, v in bi.items()}, "measured": sorted(bm),
               "modules": mods_out(w, run.modules), "wall": run.wall, "startup": max(0.0, run.wall - dur),
               "collection_incomplete": bool(run.collect_failed or run.crashed or run.missing
                                            or set(run.collected) != set(run.tests)
                                            or run.returncode not in (0, 1, 5)),
               "crashed": run.crashed and not run.tests, "tail": run.stderr_tail[-2000:]}
        if not got["crashed"] and not got["collection_incomplete"]:
            cache.put("map", {"files": batch, "measured": sorted(measured)}, got)
        return got

    ran = run_batches(ws, todo, run_one, progress) if todo else {}
    for i, batch in enumerate(batches):     # merged in batch order, however many ran at once
        got = cached.get(i, ran.get(i))
        if got is None or isinstance(got, tuple):
            # a partial map keeps every batch that finished; the files of the others are listed
            info["complete"] = False
            if isinstance(got, tuple) and info["timed_out_batch"] is None:
                info["timed_out_batch"] = i + 1
            if batch is not None:
                info.setdefault("unmapped", []).extend(batch)
            continue
        if i in cached:
            info["from_cache"] += 1
        if got.get("collection_incomplete"):
            info["collection_incomplete"] = True
        if got.get("crashed"):
            info.setdefault("crashed_batches", []).append({"files": (batch or [])[:5], "tail": got.get("tail", "")})
        clean.update(got["clean"])
        for r, per in got["lines"].items():
            dst = lines.setdefault(r, {})
            for k, v in per.items():
                dst.setdefault(int(k), set()).update(v)
        for r, per in got.get("collect", {}).items():
            dst = coll.setdefault(r, {})
            for k, v in per.items():
                dst.setdefault(int(k), set()).update(v)
        for r, v in got["import_only"].items():
            imp.setdefault(r, set()).update(v)
        for r in got["measured"]:
            meas[r] = ws.path(r)
        modules.update(mods_in(ws, got["modules"]))
        startup.append(got["startup"])
        info["batches"] += 1
        info["files_mapped"] += len(batch) if batch else 0
    credit_collect(lines, coll)     # import-time lines: credited after every batch is merged
    for r in imp:
        imp[r] -= set(lines.get(r, {}))
    info["wall_s"] = round(time.perf_counter() - t0, 2)

    class _Run:   # what check needs from the map run
        pass
    run = _Run()
    run.modules, run.crashed = modules, bool(batches) and info["batches"] > 0 and not clean
    run.stderr_tail = "\n".join(c["tail"] for c in info.get("crashed_batches", []))[-2000:]
    cm = CovMap(clean=clean, lines=lines, import_only=imp, measured_files=meas, wall=info["wall_s"],
                startup=(sorted(startup)[len(startup) // 2] if startup else 0.0), run=run)
    cm.outside_copy = outside_copy(ws, measured, meas, modules)
    cm.collect = coll
    info["digest"] = map_digest(cm)
    return cm, info


def outside_copy(ws, rel_files, measured, modules):
    """Files of interest the tests imported from outside the copy (e.g. an installed copy)."""
    root = os.path.realpath(ws.root)
    out = []
    for r in rel_files:
        if r in measured:
            continue
        parts = r.split("/")
        tails = {"/" + "/".join(parts[i:]) for i in range(len(parts))}
        for m in modules.values():
            mp = os.path.realpath(m).replace(os.sep, "/")
            if not mp.startswith(root) and any(mp.endswith(t) for t in tails if t.count("/") >= 2 or t == "/" + r):
                out.append(r)
                break
    return out


def read_external(path, ws, rel_files):
    """Per-test lines from an existing coverage data file (pytest-cov contexts look like
    'tests/test_x.py::test_y|run'). Returns {rel: {line: set(nodeids)}} or None."""
    import coverage
    if not os.path.exists(path):
        return None
    data = coverage.CoverageData(basename=path)
    data.read()
    if not data.measured_contexts() - {""}:
        return None
    want = {os.path.realpath(ws.path(r)): r for r in rel_files}
    # the data file names paths on the machine that made it: match by the repo-relative tail
    out = {}
    for f in data.measured_files():
        rel = want.get(os.path.realpath(f))
        if rel is None:
            fs = f.replace(os.sep, "/")
            rel = next((r for r in rel_files if fs.endswith("/" + r)), None)
        if rel is None:
            continue
        per = {}
        for ln, ctxs in (data.contexts_by_lineno(f) or {}).items():
            ts = {c.split("|", 1)[0] for c in ctxs if c and "::" in c}
            if ts:
                per[ln] = ts
        out[rel] = per
    return out


def _map_files_xc(ws, test_files, measured, deadline, progress, label, n_batches, xc):
    """Cross-commit map. Same result as map_files, but entries are per test file and keyed on content
    (xcache.py). Every project source file is measured, so an entry stays usable on a later
    commit for any changed file."""
    measured = sorted(measured)
    clean, lines, imp, meas, modules, startup, coll = {}, {}, {}, {}, {}, [], {}
    info = {"test_files": len(test_files), "files_mapped": 0, "batches": 0, "from_cache": 0, "complete": True,
            "wall_s": 0.0, "timed_out_batch": None, "cross_commit": True, "no_entry": {}}
    t0 = time.perf_counter()
    want = set(measured)
    missing = []
    for f in test_files:
        e = xc.get_map(f)
        if e is None:
            missing.append(f)
            continue
        info["from_cache"] += 1
        info["files_mapped"] += 1
        clean.update(e["clean"])
        for r, per in e["lines"].items():
            if r in want:
                dst = lines.setdefault(r, {})
                for k, v in per.items():
                    dst.setdefault(int(k), set()).update(v)
        for r, ls in e.get("collect", {}).items():     # lines this file's import ran
            if r in want:
                dst = coll.setdefault(r, {})
                for k in ls:
                    dst.setdefault(int(k), set()).update(e["clean"])
        for r in e.get("measured", []):
            if r in want:
                meas[r] = ws.path(r)
        modules.update(mods_in(ws, e.get("modules", {})))
        startup.append(e.get("startup", 0.0))
    if missing and not progress.detail:
        progress.note("%s: %d of %d test files mapped on earlier runs; mapping %d"
                      % (label, info["from_cache"], len(test_files), len(missing)))
    if progress.detail and test_files:
        if not missing:
            progress.note("%s: every test file (%d) already mapped in the cache; nothing to map" % (label, len(test_files)))
        elif info["from_cache"]:
            progress.note("%s: resuming from a partial cache: %d of %d test files (%d%%) were already mapped; mapping %d"
                          % (label, info["from_cache"], len(test_files), 100 * info["from_cache"] // len(test_files),
                             len(missing)))
        else:
            progress.note("%s: nothing in the cache yet; mapping %d test files" % (label, len(missing)))
    meter = Meter(progress, label, len(test_files), "test files", info["from_cache"])
    allsrc = sorted(set(xc.sources) | want)
    batches = _batches(missing, n_batches) if missing else []
    done_in = {}        # batch -> test files finished in it so far (progress)
    dlock = threading.Lock()

    def run_one(w, i):
        batch = batches[i]
        left = deadline - time.perf_counter()
        if left <= 1:
            return None
        progress.note("%s: batch %d of %d (%d test files)" % (label, i + 1, len(batches), len(batch)))
        data = os.path.join(w.tmp, "xmap-%s-%d.data" % (label.replace(" ", "-"), i))

        def tick(done_ids, bset=set(batch)):
            # a file counts as done once a test of a later file has finished (files run in order)
            seen = []
            for n in done_ids:
                f = n.split("::", 1)[0]
                if f in bset and (not seen or seen[-1] != f):
                    seen.append(f)
            with dlock:
                done_in[i] = max(0, len(dict.fromkeys(seen)) - 1)
                n_done = info["from_cache"] + sum(done_in.values())
            meter.update(n_done)
        run = w.run_pytest(files=batch, timeout=left, cov_data=data, cov_include=[w.path(r) for r in allsrc], per_test=True,
                           tick=tick if progress.detail else None)
        if run.timed_out:
            return ("timed out",)
        bc = {}
        bl, braw, bm = read_lines(w, data, allsrc, raw=True, shared=run.shared, collect_out=bc)
        dur = sum(t.get("duration", 0.0) for t in run.tests.values())
        st = max(0.0, run.wall - dur)
        crashed = run.crashed and not run.tests
        mo = mods_out(w, run.modules)
        if crashed:
            with dlock:
                for f in batch:
                    info["no_entry"][f] = "the pytest run of its batch crashed before any test ran"
        if not crashed:
            for r, ls in braw.items():
                xc.put_imp(r, ls)
            for f in batch:
                tf = {n: v for n, v in run.tests.items() if n.split("::", 1)[0] == f}
                if not tf:      # nothing ran (e.g. a collection error): never kept for later commits
                    failed = [k for k in run.collect_failed if f == k or f.startswith(k.rstrip("/") + "/") or k == "."]
                    with dlock:
                        info["no_entry"][f] = ("it failed to collect: %s" % run.collect_failed[failed[0]] if failed else
                                               "no test of it ran (its tests may be deselected, or their ids differ "
                                               "between collection and the run)")
                    continue
                fl = {}
                for r, per in bl.items():
                    x = {str(k): sorted(t for t in v if t.split("::", 1)[0] == f) for k, v in per.items()}
                    x = {k: v for k, v in x.items() if v}
                    if x:
                        fl[r] = x
                fc = {r: sorted(k for k, v in per.items() if any(t.split("::", 1)[0] == f for t in v))
                      for r, per in bc.items()}     # lines this file's import at collection ran
                fc = {r: v for r, v in fc.items() if v}
                xc.put_map(f, {"clean": tf, "lines": fl, "measured": sorted(r for r in bm if r in fl or r in want or r in fc),
                               "modules": mo, "startup": st, "collect": fc})
        with dlock:
            done_in[i] = len(batch)
            n_done = info["from_cache"] + sum(done_in.values())
        meter.update(n_done)
        est = getattr(progress, "estimator", None)
        if est is not None and not crashed:
            est.batch(batch, run.tests, st, "batch %d of %d" % (i + 1, len(batches)))
        return {"tests": run.tests, "bl": bl, "braw": braw, "bm": bm, "bc": bc, "st": st, "crashed": crashed,
                "modules": mo, "tail": run.stderr_tail[-2000:]}

    ran = run_batches(ws, list(range(len(batches))), run_one, progress) if batches else {}
    for i, batch in enumerate(batches):     # merged in batch order, however many ran at once
        got = ran.get(i)
        if got is None or isinstance(got, tuple):
            # a partial map keeps every batch that finished; the files of the others are listed
            info["complete"] = False
            if isinstance(got, tuple) and info["timed_out_batch"] is None:
                info["timed_out_batch"] = i + 1
            info.setdefault("unmapped", []).extend(batch)
            continue
        if got["crashed"]:
            info.setdefault("crashed_batches", []).append({"files": batch[:5], "tail": got["tail"]})
        bl, braw, bm, bc = got["bl"], got["braw"], got["bm"], got["bc"]
        clean.update(got["tests"])
        for r, per in bl.items():
            if r in want:
                dst = lines.setdefault(r, {})
                for k, v in per.items():
                    dst.setdefault(int(k), set()).update(v)
        for r, per in bc.items():
            if r in want:
                dst = coll.setdefault(r, {})
                for k, v in per.items():
                    dst.setdefault(k, set()).update(v)
        for r in bm:
            if r in want:
                meas[r] = ws.path(r)
        for r in want:
            if r in braw:
                imp.setdefault(r, set()).update(braw[r])
        modules.update(mods_in(ws, got["modules"]))
        startup.append(got["st"])
        info["batches"] += 1
        info["files_mapped"] += len(batch)
    # a batch the budget cut short in another worker may have run after a later one finished: the files
    # of every finished batch are in the cache for the next run
    info["files_done_any_order"] = info["from_cache"] + sum(len(batches[i]) for i, g in ran.items()
                                                             if g is not None and not isinstance(g, tuple))
    meter.update(info["files_mapped"])
    # lines that run when a changed module is imported: from this run, else from an earlier one
    # with the same content, else one collect-only run (it imports the test files, nothing more)
    need = [r for r in measured if r not in imp]
    for r in list(need):
        got = xc.get_imp(r)
        if got is not None:
            imp[r] = got
            meas.setdefault(r, ws.path(r))
            need.remove(r)
    if need and test_files and info["complete"] and deadline - time.perf_counter() > 1:
        progress.note("%s: lines run at import (one collect-only run)" % label)
        data = os.path.join(ws.tmp, "ximp-%s.data" % label.replace(" ", "-"))
        run = ws.run_pytest(files=list(test_files[:1]), extra=("--collect-only",), timeout=deadline - time.perf_counter(),
                            cov_data=data, cov_include=[ws.path(r) for r in need])
        if not run.timed_out:
            _, braw, bm = read_lines(ws, data, need, raw=True, shared=run.shared)
            for r in need:
                if r in braw:
                    imp[r] = braw[r]
                    xc.put_imp(r, braw[r])
                    meas[r] = ws.path(r)
    info["files_seen_done"] = meter.done      # with files finished in a batch the budget cut short
    credit_collect(lines, coll)     # import-time lines: credited after every batch and cached file is merged
    for r in imp:
        imp[r] = set(imp[r]) - set(lines.get(r, {}))
    info["wall_s"] = round(time.perf_counter() - t0, 2)

    class _Run:
        pass
    run = _Run()
    run.modules, run.crashed = modules, bool(test_files) and info["files_mapped"] > 0 and not clean
    run.stderr_tail = "\n".join(c["tail"] for c in info.get("crashed_batches", []))[-2000:]
    cm = CovMap(clean=clean, lines=lines, import_only=imp, measured_files=meas, wall=info["wall_s"],
                startup=(sorted(startup)[len(startup) // 2] if startup else 0.0), run=run)
    cm.outside_copy = outside_copy(ws, measured, meas, modules)
    cm.collect = coll
    info["digest"] = map_digest(cm)
    return cm, info
