"""A private copy of the repo, and pytest runs inside it.

dyetb never edits the user's files. Breaks are written into a copy, one at a time, and
the file is restored after each run.

Stale bytecode: a same-length edit once gave a false
"survived" because Python loaded an old .pyc. Every run here therefore:
  - removes every __pycache__ folder from the copy before the first run,
  - sets PYTHONDONTWRITEBYTECODE=1 (no new .pyc files are written),
  - sets PYTHONPYCACHEPREFIX to an empty private folder (old .pyc are never looked up),
  - passes -p no:cacheprovider.
"""
import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

IGNORE_DIRS = {".git", "__pycache__", ".venv", "venv", ".tox", ".nox", "node_modules", ".mypy_cache",
               ".pytest_cache", ".ruff_cache", "mutants", ".dyetb-work", ".hypothesis", ".dyetb"}


def _ignore(dirpath, names):
    return [n for n in names if n in IGNORE_DIRS]


def _have(mod):
    import importlib.util
    return importlib.util.find_spec(mod) is not None


@dataclass
class RunResult:
    tests: dict                 # nodeid -> {"outcome", "duration"}
    missing: list               # selected node ids pytest did not collect
    modules: dict = field(default_factory=dict)
    wall: float = 0.0
    timed_out: bool = False
    crashed: bool = False       # no results file: pytest died or could not start
    internal_error: bool = False  # pytest exit 3 (INTERNALERROR): pytest itself broke, e.g. a module ended the process at import
    returncode: int = 0
    stderr_tail: str = ""
    collected: list = field(default_factory=list)
    shared: dict = field(default_factory=dict)     # shared coverage context -> test ids (plugin.SHARED)
    collect_failed: dict = field(default_factory=dict)  # test file or folder pytest could not collect -> reason
    timed_out_tests: list = field(default_factory=list)  # tests stopped by the per-test timeout (outcome "timed out")


TICK_S = 5.0


def default_jobs():
    """Worker processes for mapping: DYETB_JOBS, else the CPUs this process may use."""
    v = os.environ.get("DYETB_JOBS", "").strip()
    if v:
        try:
            return max(1, int(v))
        except ValueError:
            pass
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except AttributeError:
        return max(1, os.cpu_count() or 1)


def _finished(stream):
    try:
        with open(stream) as fh:
            return [ln.rstrip("\n") for ln in fh if ln.strip()]
    except OSError:
        return []


def _communicate(p, timeout, tick, stream):
    """p.communicate(timeout), calling tick(finished node ids) about every TICK_S seconds meanwhile.
    Raises subprocess.TimeoutExpired once `timeout` has passed, as communicate does."""
    from . import resources
    end = None if timeout is None else time.perf_counter() + timeout
    last_tick = time.perf_counter()
    while True:
        wait = 1.0 if end is None else min(1.0, end - time.perf_counter())
        try:
            return p.communicate(timeout=max(0.01, wait))
        except subprocess.TimeoutExpired:
            if end is not None and time.perf_counter() >= end:
                raise
            resources.check()       # disk, memory, a stop signal: raises ResourceEnded (resources.py)
            if tick is None or not stream or time.perf_counter() - last_tick < TICK_S:
                continue
            last_tick = time.perf_counter()
            try:
                tick(_finished(stream))
            except Exception:  # noqa: BLE001  (a progress line never stops a run)
                pass


@dataclass
class Workspace:
    src_root: str
    root: str = ""
    tmp: str = ""
    import_roots: list = field(default_factory=list)
    extra_args: list = field(default_factory=list)
    server: object = None
    keep_logs: bool = False      # on a failure the logs stay (the repo copy is removed)
    server_dropped: str = ""     # why the fork server was stopped during the run (every later run starts a new process)
    config: object = None        # dyetb/config.py Config; read from src_root when not given
    jobs: int = 0                # parallel mapping: worker processes (0 = default_jobs())
    test_timeout: float = 0.0    # seconds per test in map and screening runs (per_test=True); 0: none
    worker: int = 0              # in a worker's copy (clone): its number, 1..; DYETB_WORKER in its pytest runs (unset in the main copy)
    counts: list = field(default_factory=list)      # tests run, per pytest run (shared with the workers' copies)
    _originals: dict = field(default_factory=dict)

    def __post_init__(self):
        self.src_root = os.path.abspath(self.src_root)
        if self.config is None:
            from .config import load
            self.config = load(self.src_root)       # before the copy: a configuration error costs nothing
        self.tmp = tempfile.mkdtemp(prefix="dyetb-")
        self.root = os.path.join(self.tmp, "repo")
        try:
            shutil.copytree(self.src_root, self.root, ignore=_ignore, symlinks=True)
        except BaseException:       # a copy that failed (a full disk) is not left behind
            shutil.rmtree(self.tmp, ignore_errors=True)
            raise
        for dirpath, dirnames, _ in os.walk(self.root):
            if "__pycache__" in dirnames:
                shutil.rmtree(os.path.join(dirpath, "__pycache__"), ignore_errors=True)
                dirnames.remove("__pycache__")
        self.pycache = os.path.join(self.tmp, "pycache-empty")
        os.makedirs(self.pycache)
        self.logs = os.path.join(self.tmp, "logs")       # one line per pytest run; full output of a run that went wrong
        os.makedirs(self.logs)
        self._nrun = 0
        self.import_roots = [self.root]
        if os.path.isdir(os.path.join(self.root, "src")):
            self.import_roots.insert(0, os.path.join(self.root, "src"))
        for s in self.config.source or ():      # a configured source folder of top-level modules is importable
            if os.path.isdir(self.path(s)) and not os.path.exists(self.path(s + "/__init__.py")):
                self.add_import_root(s)
        # pytest options that keep every run comparable
        self.extra_args = ["-p", "no:cacheprovider", "-p", "no:randomly"]
        if _have("xdist"):
            self.extra_args += ["-n", "0"]
        if _have("pytest_cov"):
            self.extra_args += ["--no-cov"]

    def clone(self, k):
        """A worker's own copy of this copy, for running test files in parallel (mapping). It lives
        inside this workspace's folder: close() removes it, keep_logs keeps its logs."""
        w = copy.copy(self)
        w.tmp = tempfile.mkdtemp(prefix="worker%d-" % k, dir=self.tmp)
        w.root = os.path.join(w.tmp, "repo")
        try:
            shutil.copytree(self.root, w.root, symlinks=True)
        except BaseException:
            shutil.rmtree(w.tmp, ignore_errors=True)
            raise
        w.pycache = os.path.join(w.tmp, "pycache-empty")
        os.makedirs(w.pycache)
        w.logs = os.path.join(w.tmp, "logs")
        os.makedirs(w.logs)
        w._nrun, w.server, w.worker, w._originals, w.keep_logs = 0, None, k, {}, True
        w.import_roots = [w.root + r[len(self.root):] if r == self.root or r.startswith(self.root + os.sep) else r
                          for r in self.import_roots]
        w.extra_args = list(self.extra_args)
        for a in ("_cfg_cache",):
            w.__dict__[a] = dict(self.__dict__.get(a, {}))
        return w

    def add_import_root(self, rel_dir):
        p = os.path.join(self.root, rel_dir) if rel_dir else self.root
        if p not in self.import_roots:
            self.import_roots.insert(0, p)

    def path(self, rel):
        return os.path.join(self.root, rel)

    def env(self, extra=None):
        env = dict(os.environ)
        tool_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        parts = self.import_roots + [tool_dir]
        if env.get("PYTHONPATH"):
            parts.append(env["PYTHONPATH"])
        env.update({"PYTHONPATH": os.pathsep.join(parts), "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPYCACHEPREFIX": self.pycache, "PYTHONHASHSEED": "0"})
        env["DYETB_REPO_ROOT"] = self.root       # test ids are named from here, whatever folder pytest starts in
        if self.worker:     # a parallel mapping worker's own copy (1..); the main copy's runs keep the environment as it was
            env["DYETB_WORKER"] = str(self.worker)
        for k in ("DYETB_RESULTS", "DYETB_SELECT", "DYETB_COV_DATA", "DYETB_COV_INCLUDE", "DYETB_STREAM", "DYETB_ORDER", "DYETB_SHUFFLE_FILES",
                  "DYETB_ONLY_FILES"):
            env.pop(k, None)
        if getattr(self, "only_files", None):     # collection of these test files only (collectcache.py)
            env["DYETB_ONLY_FILES"] = self.only_files
        env.update(extra or {})
        return env

    # ---- pytest configurations (a monorepo's subprojects) --------------------------------------
    def config_of(self, rel):
        """The pytest configuration that governs `rel` (a test file or folder, relative to the copy)
        when pytest is given that path: (rootdir, inifile), both relative to the copy ("" = the copy
        itself, None = no configuration file). pytest's own rule, asked of pytest."""
        d = rel if os.path.isdir(self.path(rel)) else os.path.dirname(rel)
        cache = self.__dict__.setdefault("_cfg_cache", {})
        if d not in cache:
            cache[d] = _pytest_setup(self.root, self.path(d))
        return cache[d]

    @property
    def roots(self):
        """The configured test roots (dyetb/config.py Root), or None: detected."""
        return self.config.roots

    def config_groups(self):
        """Folders below the copy's root whose own pytest configuration pytest uses for the tests
        under them (a monorepo's subprojects). Empty when one configuration (or none) covers all.
        With configured roots: the roots' folders ("" = the repo root)."""
        if self.roots is not None:
            return [r.path for r in self.roots]
        if "_groups" not in self.__dict__:
            self._groups = config_groups(self.root, self.config_of)
        return self._groups

    def group_of(self, rel):
        """The subproject folder (config_groups) `rel` is in, or "" for the rest of the repo.
        With configured roots: the root's folder, or None when `rel` is under no root."""
        if self.roots is not None:
            r = self.config.root_of(rel)
            return None if r is None else r.path
        return max((g for g in self.config_groups() if rel == g or rel.startswith(g + "/")), key=len, default="")

    def _group_key(self, rel):
        if self.roots is not None:
            return (self.group_of(rel),)
        return (self.group_of(rel), self.config_of(rel))

    def detected(self):
        """One line: what dyetb uses when no configuration says otherwise (or what the configuration says)."""
        if self.roots is not None:
            roots = "; ".join(r.describe() for r in self.roots)
        else:
            groups = self.config_groups()
            roots = "the repo root" + (" and the subprojects %s, each in a pytest process of its own" % ", ".join(groups)
                                       if groups else "") + "; command: python -m pytest, started in the repo root"
        src = ", ".join(self.config.source) if self.config.source is not None else \
            "every .py file outside tests (tests: test_*.py, *_test.py, conftest.py, and folders named tests, test or testing)"
        return "test roots: %s. Source: %s." % (roots, src)

    def run_pytest(self, nodeids=None, files=None, timeout=None, cov_data=None, cov_include=None,
                   extra=(), stop_first=False, ordered=False, fresh=False, stream=None, shuffle_files=None, tick=None,
                   per_test=False):
        """Run pytest in the copy. Tests governed by different pytest configurations (a monorepo's
        subprojects) are run in separate pytest processes, one per configuration,
        and the results merged, so every test runs with its own subproject's settings.
        tick: called about every TICK_S seconds while pytest runs (not through the fork server) with
        the node ids of the tests finished so far, for progress lines.
        per_test: apply test_timeout to each test (map and screening runs): one that runs longer is
        recorded as "timed out" and the run goes on without it."""
        if tick is not None and not stream:
            fd, stream = tempfile.mkstemp(prefix="stream-", suffix=".txt", dir=self.tmp)
            os.close(fd)
        if nodeids is not None and files is None:
            files = sorted({n.split("::", 1)[0] for n in nodeids})
        outside = []        # with configured roots: files under no root are not run
        if files is None:
            groups = self.config_groups()
            if self.roots is not None:
                parts = [([r.path or "."], [], r) for r in self.roots]
            elif not groups:
                return self._run_one(nodeids, files, timeout, cov_data, cov_include, extra, stop_first, ordered,
                                     fresh, stream, shuffle_files, tick=tick, per_test=per_test)
            else:
                parts = [(None, ["--ignore=" + g for g in groups], None)] + [([g], [], None) for g in groups]
        else:
            by = {}
            for f in files:
                k = self._group_key(f)
                if k[0] is None:
                    outside.append(f)
                    continue
                by.setdefault(k, []).append(f)
            if len(by) <= 1 and self.roots is None:
                return self._run_one(nodeids, files, timeout, cov_data, cov_include, extra, stop_first, ordered,
                                     fresh, stream, shuffle_files, tick=tick, per_test=per_test)
            pos = {n: i for i, n in enumerate(nodeids or [])}
            fpos = lambda fs: min((pos.get(n, 0) for n in (nodeids or []) if n.split("::", 1)[0] in fs), default=0)
            parts = sorted(((fs, [], None if self.roots is None else self.config.root_of(fs[0])) for fs in by.values()),
                           key=lambda x: (fpos(x[0]) if ordered else 0, x[0]))
        t_end = None if timeout is None else time.perf_counter() + timeout
        results, datas = [], []
        for i, (fs, more, root) in enumerate(parts):
            left = None if t_end is None else max(0.1, t_end - time.perf_counter())
            ids = None if nodeids is None else [n for n in nodeids if n.split("::", 1)[0] in set(fs)]
            data = None if not cov_data else "%s.g%d" % (cov_data, i)
            r = self._run_one(ids, fs, left, data, cov_include, tuple(extra) + tuple(more), stop_first, ordered,
                              fresh, stream, shuffle_files, root=root, tick=tick, per_test=per_test)
            results.append(r)
            if data:
                datas.append(data)
            if r.timed_out or (stop_first and (r.crashed or any(t.get("outcome") in ("failed", "error")
                                                                  for t in r.tests.values()))):
                break
        if cov_data and not any(r.timed_out for r in results):     # a run cut short is not used; do not spend time merging it
            _combine(cov_data, datas)
        out = RunResult(tests={}, missing=[], modules={}, collected=[])
        out.missing += [n for n in nodeids or () if n.split("::", 1)[0] in set(outside)]
        for r in results:
            out.tests.update(r.tests)
            out.missing += r.missing
            out.modules.update(r.modules)
            out.collected += r.collected
            out.collect_failed.update(r.collect_failed)
            out.timed_out_tests += r.timed_out_tests
            for k, v in r.shared.items():
                out.shared[k] = sorted(set(out.shared.get(k, [])) | set(v))
            out.wall += r.wall
            out.timed_out |= r.timed_out
            out.crashed |= r.crashed
            out.internal_error |= r.internal_error
            out.returncode = out.returncode or r.returncode
            out.stderr_tail = (out.stderr_tail + "\n" + r.stderr_tail).strip()[-3000:]
        out.groups = len(parts)
        return out

    def _run_one(self, nodeids=None, files=None, timeout=None, cov_data=None, cov_include=None,
                 extra=(), stop_first=False, ordered=False, fresh=False, stream=None, shuffle_files=None, root=None,
                 tick=None, per_test=False):
        """Run pytest in the copy. nodeids: run only these (by deselection). files: paths to pass
        to pytest (defaults to the files of the node ids, or the repo's own testpaths).
        stop_first: stop at the first failing test (-x). ordered: run in the order of nodeids.
        fresh: always start a new Python process (never the fork server).
        root: a configured test root (its command and the folder pytest starts in); None: detected."""
        fd, res = tempfile.mkstemp(prefix="res-", suffix=".json", dir=self.tmp)
        os.close(fd)
        os.unlink(res)
        envx = {"DYETB_RESULTS": res}
        if per_test and self.test_timeout > 0:
            envx["DYETB_TEST_TIMEOUT"] = "%g" % self.test_timeout
        pyargs = ["-q", "-p", "dyetb.plugin", *self.extra_args, *extra]
        cwd = self.path(root.cwd) if root is not None and root.cwd else self.root
        if stop_first:
            pyargs.append("-x")
        if nodeids is not None:
            fd, sel = tempfile.mkstemp(prefix="sel-", suffix=".txt", dir=self.tmp)
            with os.fdopen(fd, "w") as fh:
                fh.write("\n".join(nodeids) + "\n")
            envx["DYETB_SELECT"] = sel
            if ordered:
                envx["DYETB_ORDER"] = "1"
            if files is None:
                files = sorted({n.split("::", 1)[0] for n in nodeids})
        if stream:
            envx["DYETB_STREAM"] = stream
        if shuffle_files:
            envx["DYETB_SHUFFLE_FILES"] = shuffle_files
        if cov_data:
            envx["DYETB_COV_DATA"] = cov_data
            inc = os.pathsep.join(cov_include or [])
            if len(inc) > 60000:
                fd, incf = tempfile.mkstemp(prefix="inc-", suffix=".txt", dir=self.tmp)
                with os.fdopen(fd, "w") as fh:
                    fh.write("\n".join(cov_include))
                inc = "@" + incf
            envx["DYETB_COV_INCLUDE"] = inc
        # paths are named from the repo root; pytest is given them from the folder it starts in
        pyargs += [p if cwd == self.root else os.path.relpath(self.path(p), cwd) for p in (files or [])]
        if root is not None:
            pyargs = list(root.pytest_args) + pyargs
        own = root is None or root.in_process
        timed_out, out, err = False, "", ""
        t0 = time.perf_counter()
        if self.server is not None and not fresh and not cov_data and own:
            log = os.path.join(self.tmp, "child.log")
            reply = self.server.run(pyargs, envx, timeout, log, cwd)
            rc, timed_out = reply["rc"], reply["timed_out"]
            try:
                with open(log, errors="replace") as fh:
                    out = fh.read()[-3000:]
            except OSError:
                pass
        else:
            argv = [sys.executable, "-m", "pytest"] if root is None else root.argv()
            try:
                p = subprocess.Popen([*argv, *pyargs], cwd=cwd, env=self.env(envx),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            except OSError as e:        # a configured command that is not there
                p, rc, err = None, 127, "the configured command %r could not start: %s" % (" ".join(argv), e)
            try:
                if p is not None:
                    out, err = _communicate(p, timeout, tick, stream)
                    rc = p.returncode
            except subprocess.TimeoutExpired:
                # stop the whole process group: a child that still holds the output pipes would
                # otherwise keep dyetb waiting past its budget
                timed_out, rc = True, -9
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                try:
                    out, err = p.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    out, err = "", ""
            except BaseException:
                # disk or memory ran out, or dyetb was told to stop, while this run went on: its
                # processes must not outlive dyetb
                if p is not None and p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        p.kill()
                    try:
                        p.communicate(timeout=5)       # reaped, so its memory use is in the report
                    except (subprocess.TimeoutExpired, OSError, ValueError):
                        pass
                raise
        wall = time.perf_counter() - t0
        from . import resources
        resources.check(force=True)     # a run that ended because the disk filled or memory ran out
        tests, missing, modules, crashed, collected, shared, failed = {}, [], {}, False, [], {}, {}
        data = None
        if os.path.exists(res):
            # a run stopped while writing (an older plugin, a full disk) leaves an unreadable file: no results
            try:
                with open(res) as fh:
                    data = json.load(fh)
            except ValueError:
                data = None
            os.unlink(res)
        if data is not None:
            tests, missing, modules = data["tests"], data["missing"], data.get("modules", {})
            collected = data.get("collected", [])
            shared = data.get("shared") or {}
            failed = data.get("collect_failed") or {}
        else:
            crashed = not timed_out
        tail = ((out or "")[-1500:] + "\n" + (err or "")[-1500:]).strip()
        self.counts.append(len(tests))
        self._log(pyargs, envx, rc, wall, timed_out, crashed, out, err)
        res_out = RunResult(tests=tests, missing=missing, modules=modules, wall=wall, timed_out=timed_out,
                            crashed=crashed, internal_error=(not timed_out and rc == 3), returncode=rc,
                            stderr_tail=tail, collected=collected, shared=shared, collect_failed=failed)
        res_out.timed_out_tests = list((data or {}).get("timed_out") or [])
        if data is not None and data.get("hard_timeout") and not stop_first:
            res_out = self._after_hard_timeout(res_out, timeout, cov_data, cov_include, extra, ordered, fresh, stream,
                                               root, tick, per_test)
        return res_out

    def _after_hard_timeout(self, r, timeout, cov_data, cov_include, extra, ordered, fresh, stream, root, tick, per_test):
        """A test ran past the per-test timeout and did not stop when interrupted: its process ended with the
        results so far. The tests it had not reached run again, in a new process, without the timed-out ones;
        results and coverage are merged."""
        rest = [n for n in r.collected if n not in r.tests and n not in r.timed_out_tests]
        left = None if timeout is None else timeout - r.wall
        if not rest or (left is not None and left <= 1):
            r.timed_out = r.timed_out or bool(rest)
            return r
        part = None
        if cov_data:
            part = cov_data + ".h%d" % len(r.timed_out_tests)
            if os.path.exists(cov_data):
                os.replace(cov_data, part)
        r2 = self._run_one(rest, None, left, cov_data + ".r" if cov_data else None, cov_include, extra, False, ordered,
                           fresh, stream, None, root=root, tick=tick, per_test=per_test)
        if cov_data:
            _combine(cov_data, [part, cov_data + ".r"])
        r.tests.update(r2.tests)
        r.missing += r2.missing
        r.modules.update(r2.modules)
        for k, v in r2.shared.items():
            r.shared[k] = sorted(set(r.shared.get(k, [])) | set(v))
        r.collect_failed.update(r2.collect_failed)
        r.timed_out_tests += r2.timed_out_tests
        r.wall += r2.wall
        r.timed_out, r.crashed = r2.timed_out, r2.crashed and not r.tests
        r.stderr_tail = (r.stderr_tail + "\n" + r2.stderr_tail).strip()[-3000:]
        return r

    # ---- fork server (later runs skip the imports) ---------------------------------------------
    def start_server(self, modules):
        """Start the fork server and preload the modules the suite loaded from outside the copy.
        Returns a note for the report. If anything from the copy ends up loaded in the server,
        the server is not used (every run then starts a fresh process)."""
        root = os.path.realpath(self.root)
        names = sorted(n for n, f in modules.items()
                       if f and not os.path.realpath(f).startswith(root) and n != "__main__"
                       and not n.startswith("dyetb."))
        srv = _Server(self)
        info = srv.request({"preload": names, "forbid_root": root})
        if info.get("contaminated"):
            srv.close()
            return {"used": False, "why": "preloading imported project code: %s" % ", ".join(info["contaminated"][:5])}
        self.server = srv
        return {"used": True, "preloaded": info.get("loaded", 0), "preload_failed": info.get("failed", 0)}

    def drop_server(self, why):
        """Stop using the fork server: every later run starts a new Python process."""
        if self.server is not None:
            try:
                self.server.close()
            except Exception:  # noqa: BLE001  (a dead fork server is already not used)
                pass
            self.server = None
        self.server_dropped = why

    def swap(self, rel, new_text):
        """Context manager: write new_text to rel in the copy, restore afterwards."""
        ws = self

        class _Swap:
            def __enter__(self_):
                p = ws.path(rel)
                with open(p, "rb") as fh:
                    self_.orig = fh.read()
                ws._originals[rel] = self_.orig
                with open(p, "wb") as fh:
                    fh.write(new_text.encode("utf-8") if isinstance(new_text, str) else new_text)
                return self_

            def __exit__(self_, *exc):
                with open(ws.path(rel), "wb") as fh:
                    fh.write(self_.orig)
                return False
        return _Swap()

    def _log(self, pyargs, envx, rc, wall, timed_out, crashed, out, err):
        """Every run gets a line in logs/runs.log; a run that did not end normally
        (pytest exit other than 0, 1 or 5, a crash, or a timeout) also gets its whole output."""
        self._nrun += 1
        odd = crashed or timed_out or rc not in (0, 1, 5)
        try:
            with open(os.path.join(self.logs, "runs.log"), "a") as fh:
                fh.write("%d\t%s\trc=%s\t%.1fs%s%s\tpytest %s%s\n" % (
                    self._nrun, time.strftime("%H:%M:%S"), rc, wall, "\ttimed out" if timed_out else "",
                    "\tcrashed" if crashed else "", " ".join(pyargs)[:400],
                    "\t(tests chosen by file)" if "DYETB_SELECT" in envx else ""))
            if odd:
                with open(os.path.join(self.logs, "run-%04d.txt" % self._nrun), "w") as fh:
                    fh.write("pytest %s\nexit %s, %.1f s%s%s\n\n--- stdout ---\n%s\n--- stderr ---\n%s\n" % (
                        " ".join(pyargs), rc, wall, ", timed out" if timed_out else "", ", crashed" if crashed else "",
                        out or "", err or ""))
        except OSError:
            pass

    def close(self):
        """Remove the work folder. With keep_logs (a failure) only the repo copy is
        removed: logs, results and the isolation instrument's records (dyetb audit) stay, at self.tmp."""
        if self.server is not None:
            try:
                self.server.close()
            except Exception:  # noqa: BLE001  (a dead fork server must not hide the real error)
                pass
            self.server = None
        if self.keep_logs:
            shutil.rmtree(self.root, ignore_errors=True)
            shutil.rmtree(self.pycache, ignore_errors=True)
            for d in os.listdir(self.tmp) if os.path.isdir(self.tmp) else ():     # workers' copies (clone)
                if d.startswith("worker"):
                    shutil.rmtree(os.path.join(self.tmp, d, "repo"), ignore_errors=True)
                    shutil.rmtree(os.path.join(self.tmp, d, "pycache-empty"), ignore_errors=True)
            return
        shutil.rmtree(self.tmp, ignore_errors=True)


def keep_note(ws, code, report=None):
    """On any failure (exit 2 or more) the logs are kept; returns the line that says where."""
    if ws is None or code < 2:
        return None
    ws.keep_logs = True
    if report is not None:
        report["logs"] = ws.tmp
    return ("Logs of this run are kept in %s (logs/runs.log lists every pytest run; logs/run-*.txt hold the "
            "output of runs that went wrong)." % ws.tmp)


def note_crash(ws, exc):
    """An internal error: keep the logs, write the traceback next to them, tell the caller where."""
    import traceback
    if ws is None:
        return
    ws.keep_logs = True
    try:
        with open(os.path.join(ws.logs, "traceback.txt"), "w") as fh:
            fh.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except OSError:
        pass
    exc.dyetb_logs = ws.tmp


_CONFIG_NAMES = ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")


_PROJECT_NAMES = _CONFIG_NAMES + ("setup.py",)


def config_groups(root, config_of=None):
    """Folders below `root` that are a pytest root of their own: each subproject's tests are run in
    a pytest process of their own, as when pytest is started inside that subproject.
     - a folder whose own pytest configuration governs the tests under it;
     - a folder with a project file (pyproject.toml, setup.py, setup.cfg, ...) but no pytest
       configuration anywhere above or in it, holding tests. Older pytest (before 8.1) gives such a
       folder no rootdir of its own, so collected from the root, two subprojects' tests/test_api.py
       (no __init__.py) clash ("import file mismatch"), and `from conftest import ...` finds the
       other subproject's conftest. The outermost such folder is the root."""
    config_of = config_of or (lambda rel: _pytest_setup(root, os.path.join(root, rel)))
    found, bare = set(), set()
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.startswith("."))
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        if rel == "." or not any(f in _PROJECT_NAMES for f in files):
            continue
        cfg = config_of(rel)
        if cfg[0] == rel and any(f in _CONFIG_NAMES for f in files):
            found.add(rel)
        elif cfg[1] is None and _has_tests(dirpath):
            bare.add(rel)
    for rel in sorted(bare):
        if not any(rel == g or rel.startswith(g + "/") for g in found | bare if g != rel):
            found.add(rel)
    return sorted(found)


def _has_tests(path):
    for dirpath, dirnames, files in os.walk(path):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        if any(f.endswith(".py") and (f.startswith("test_") or f.endswith("_test.py")) for f in files):
            return True
    return False


def _pytest_setup(root, path):
    """(rootdir, inifile) pytest chooses for `pytest <path>` started in `root`, relative to root."""
    from pathlib import Path

    def rel(p):
        if p is None:
            return None
        r = os.path.relpath(str(p), root).replace(os.sep, "/")
        return "" if r == "." else r
    try:
        from _pytest.config.findpaths import determine_setup
        try:
            got = determine_setup(inifile=None, args=[path], rootdir_cmd_arg=None, invocation_dir=Path(root))
        except TypeError:          # pytest 7: positional, invocation_dir optional
            got = determine_setup(None, [path], None, Path(root))
        return rel(got[0]), rel(got[1])
    except Exception:  # noqa: BLE001  (a private pytest API: if it changes, treat the repo as one configuration)
        return "", None


def _combine(dst, parts):
    """Merge per-configuration coverage data files (contexts included) into one file."""
    import coverage
    out = coverage.CoverageData(basename=dst)
    for p in parts:
        if os.path.exists(p):
            src = coverage.CoverageData(basename=p)
            src.read()
            out.update(src)
    out.write()


class _Server:
    def __init__(self, ws):
        self.p = subprocess.Popen([sys.executable, "-m", "dyetb.forkserver"], cwd=ws.root, env=ws.env(),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, start_new_session=True)

    def request(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("fork server stopped")
        return json.loads(line)

    def run(self, args, env, timeout, log, cwd=None):
        return self.request({"run": {"args": args, "env": env, "timeout": timeout, "log": log, "cwd": cwd}})

    def close(self):
        try:
            self.p.stdin.write(json.dumps({"quit": True}) + "\n")
            self.p.stdin.flush()
            self.p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.p.kill()
