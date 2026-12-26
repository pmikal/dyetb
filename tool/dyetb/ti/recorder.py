"""pytest plugin that records, during an ordinary run, what each test depended on. Loaded by `dyetb record`
through PYTEST_PLUGINS (so it reaches pytest under make, tox and xdist workers), configured by env:

DYETB_RECORD_OUT   folder for record files; one file per pytest process
DYETB_RECORD_META  JSON: revision, provenance, shard (written into the header)

It never changes outcomes: every hook is a wrapper that yields first-hand results through, and an error of
its own turns recording off for the rest of the process (`recorder_error` in the trailer), never the test.

What is attributed to whom. Code runs in a context: a test (setup, call, teardown), the import of a test file
or conftest at collection, or the setup or teardown of a fixture of wider scope. A test depends on its own
context, its file's collection context, every wider fixture context it uses, and the contexts that
filled shared state it can see (below). Mechanism: function starts through sys.monitoring (Python 3.12+), each
code object once per context; before 3.12 sys.settrace call events, only when no other tracer is in use.

Shared state. A function memoized by functools, or one that writes a module global, runs once per process and
is then only read. A context that names such a function or global also depends on what the filling context
ran. A function that looks at a container or attribute and fills it (`if k not in self.cache: ...`) counts with all it
has reached so far in the process. An object changed by one function and read by another is not seen (contract, limits)."""
import atexit
import dis
import gc
import json
import os
import re
import sys
import sysconfig
import threading
import time

import pytest

from . import CONTRACT, RECORD_FORMAT
from .units import MODULE, FileUnits, blob_sha

OUT, META = os.environ.get("DYETB_RECORD_OUT"), os.environ.get("DYETB_RECORD_META")
CLOCK = {"time", "time_ns", "monotonic", "perf_counter", "now", "utcnow", "today", "localtime", "gmtime"}
RANDOM = {"random", "randint", "randrange", "choice", "choices", "shuffle", "sample", "uniform", "uuid1", "uuid4",
          "urandom", "token_hex", "token_bytes", "token_urlsafe", "default_rng", "rand", "randn"}
PROBE = {"exists", "is_file", "is_dir", "isfile", "isdir", "stat", "lstat", "getmtime", "getsize", "access"}
CO_GENERATED = "<"


class Recorder:
    def __init__(self, config):
        self.root = os.path.realpath(os.environ.get("DYETB_RECORD_ROOT") or str(config.invocation_params.dir)) + os.sep
        self.rootdir = os.path.realpath(str(config.rootpath)) + os.sep
        self.worker = os.environ.get("PYTEST_XDIST_WORKER", "")
        self.error = None
        self.files, self.funits, self.unit_ids, self.sets, self.ctx = {}, {}, {}, {}, {}
        self.codes, self.memo, self.filled = {}, {}, {}
        self.fired, self.archives = [], {}
        self.alive, self.types, self.looked, self.look_s = set(), set(), 0, 0.0
        self.edges, self.lazy, self.by_name, self.blobs, self.parts = {}, {}, {}, {}, {}
        self.stack = []
        self.tests, self.reports, self.items = {}, {}, {}
        self.kind = "none"
        self.busy = threading.local()
        self.cost, self.t0 = 0.0, time.perf_counter()
        self.collected, self.collect_failed = 0, []
        name = "%s-%s-%d.jsonl" % (os.environ.get("DYETB_RECORD_RUN", "run"), self.worker or "main", os.getpid())
        os.makedirs(OUT, exist_ok=True)
        self.path = os.path.join(OUT, name)
        self.fh = open(self.path + ".part", "w", encoding="utf-8")
        from .envid import environment
        self.libs = tuple(os.path.realpath(p) + os.sep for p in {
            sysconfig.get_paths()[k] for k in ("stdlib", "platstdlib", "purelib", "platlib")} | {sys.prefix, sys.base_prefix})
        self.tmp = tuple({os.path.realpath(p) + os.sep for p in ("/tmp", "/var/tmp", os.environ.get("TMPDIR", "/tmp"))})
        self.put({"k": "head", "format": RECORD_FORMAT, "contract": CONTRACT, "worker": self.worker, "pid": os.getpid(),
                  "started": round(time.time(), 3), "meta": json.loads(META or "{}"), "env": environment(self.root, config.invocation_params.args)})
        self.base = self.new("process")
        self.stack = [self.base]

    def put(self, d):
        self.fh.write(json.dumps(d, separators=(",", ":")) + "\n")

    def new(self, name):
        return {"name": name, "codes": set(), "data": {}, "env": set(), "flags": set(), "dirs": set()}

    # ---- mechanism ------------------------------------------------------------------------------
    def start(self):
        mon = getattr(sys, "monitoring", None)
        if mon is not None:
            # two tools: `find` sees every function once in the process and drops all that is not the
            # project's; `tool` watches the project's functions one by one and is re-armed per context.
            # A global event cannot be re-armed for one function, and restart_events() would also wake what
            # another tool (coverage) has turned off
            ids = [t for t in (4, 3, 0, 5) if mon.get_tool(t) is None][:2]
            if len(ids) == 2:
                self.find, self.tool = ids
                for t in ids:
                    mon.use_tool_id(t, "dyetb")
                self.mon, self.kind = mon, "sys.monitoring"
                ev, disable = mon.events, mon.DISABLE
                self.events = ev.PY_START | ev.PY_RESUME
                env = {getattr(os._Environ, n).__code__ for n in ("__getitem__", "__contains__")}

                def on_find(code, offset):
                    if code in env:
                        mon.set_local_events(self.tool, code, ev.PY_START)
                    elif self.rel(code.co_filename) is not None:
                        self.stack[-1]["codes"].add(code)
                        self.fired.append(code)
                        self.called(code, sys._getframe(1).f_back)
                        mon.set_local_events(self.tool, code, self.events)
                    return disable

                def on_run(code, offset):
                    if code in env:
                        try:
                            k = sys._getframe(1).f_locals.get("key")
                            if self.wanted_env():
                                self.stack[-1]["env"].add(k if isinstance(k, str) else "?")
                        except Exception:  # noqa: BLE001
                            self.stack[-1]["env"].add("?")
                        return None
                    self.stack[-1]["codes"].add(code)
                    self.fired.append(code)
                    self.called(code, sys._getframe(1).f_back)
                    return disable
                for t, cb in ((self.find, on_find), (self.tool, on_run)):
                    mon.register_callback(t, ev.PY_START, cb)
                    mon.register_callback(t, ev.PY_RESUME, cb)
                mon.set_events(self.find, self.events)
        elif sys.gettrace() is None:
            self.kind = "sys.settrace"

            def tr(frame, event, arg):
                self.stack[-1]["codes"].add(frame.f_code)
                if self.rel(frame.f_code.co_filename) is not None:
                    self.called(frame.f_code, frame.f_back)
            self.tr = tr
            threading.settrace(tr)
            sys.settrace(tr)
        sys.addaudithook(self.audit)

    def wanted_env(self):
        """A read by the project or a library, not by pytest or this recorder themselves."""
        f = sys._getframe(3)
        while f is not None and f.f_code.co_filename.startswith(("<frozen", os.path.dirname(os.__file__) + os.sep + "os.py")) or (
                f is not None and f.f_code.co_filename.endswith(("_collections_abc.py", "/os.py"))):
            f = f.f_back
        n = f.f_code.co_filename.replace(os.sep, "/") if f is not None else ""
        return not ("/_pytest/" in n or "/pluggy/" in n or "/dyetb/" in n or "/xdist/" in n)

    def stop(self):
        if self.kind == "sys.monitoring":
            self.mon.set_events(self.find, 0)
            for c in self.codes:
                self.mon.set_local_events(self.tool, c, 0)
            for t in (self.find, self.tool):
                self.mon.free_tool_id(t)
        elif self.kind == "sys.settrace" and sys.gettrace() is self.tr:
            sys.settrace(None)
            threading.settrace(None)
        elif self.kind == "sys.settrace":
            self.error = self.error or "another tracer replaced the recorder's"
        self.done = True

    done = False

    def audit(self, event, args):
        if self.done or getattr(self.busy, "on", False):
            return
        if event not in AUDIT:
            return
        self.busy.on = True
        try:
            c = self.stack[-1]
            if event == "open":
                self.opened(c, args[0], args[1], args[2])
            elif event in ("os.listdir", "os.scandir"):
                p = os.path.realpath(os.fspath(args[0]) if args[0] is not None and not isinstance(args[0], int) else ".")
                if isinstance(p, str) and (p + os.sep).startswith(self.root) and not self.pytest_calls():
                    c["dirs"].add(os.path.relpath(p, self.root).replace(os.sep, "/"))
            elif event in ("socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto"):
                c["flags"].add("network")
            elif event == "sqlite3.connect":
                if str(args[0]) not in (":memory:", "") and not os.path.realpath(str(args[0])).startswith(self.tmp):
                    c["flags"].add("database")
            else:
                c["flags"].add("subprocess")
        except Exception:  # noqa: BLE001  (an unreadable event: the context is not fully known)
            self.stack[-1]["flags"].add("capture-error")
        finally:
            self.busy.on = False

    def pytest_calls(self):
        f = sys._getframe(1)
        while f is not None and f.f_code.co_filename == __file__:
            f = f.f_back
        for _ in range(12):
            if f is None:
                return False
            n = f.f_code.co_filename.replace(os.sep, "/")
            if n.startswith("<frozen importlib") or n.endswith("/importlib/_bootstrap_external.py") or "/_pytest/" in n:
                return True
            if n.startswith(self.root) and "/site-packages/" not in n:
                return False
            f = f.f_back
        return False

    def opened(self, c, path, mode, flags):
        if isinstance(path, int) or path is None:
            return
        p = os.fsdecode(path)
        if p.startswith(("/dev/", "/proc/self/fd")):
            return
        p = os.path.realpath(p)
        write = (isinstance(mode, str) and any(m in mode for m in "wax+")) or (
            mode is None and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if p.endswith((".pyc", ".pyo")) or "/__pycache__/" in p or p == os.path.realpath(self.path + ".part"):
            return
        if p.startswith(self.root) and not p.startswith(self.libs):
            if p.endswith(".py") and self.pytest_calls():
                return      # an import: seen as units
            rel = p[len(self.root):].replace(os.sep, "/")
            if rel.startswith((".git/", ".dyetb/", ".pytest_cache/", "pytest-cache-files-")):
                if rel.startswith(".git/"):
                    c["flags"].add("reads-git")
                return
            if write:
                if rel not in c["data"]:
                    c["data"][rel] = "written"
                c["flags"].add("writes-repo")
            elif rel not in c["data"]:
                try:
                    with open(p, "rb") as fh:
                        c["data"][rel] = self.blobs[rel] = blob_sha(fh.read())
                except OSError:
                    c["data"][rel] = self.blobs[rel] = "absent"
                f = sys._getframe(1)
                self.called(rel, f)
        elif not p.startswith(self.libs) and not p.startswith(self.tmp) and not self.pytest_calls():
            c["flags"].add("external-file")

    def called(self, what, f):
        """Remember which project function `what` (a code object, or the path of a data file) was reached from."""
        for _ in range(25):
            if f is None:
                return
            c = f.f_code
            if self.files.get(c.co_filename) is not None:
                if what is not c:
                    self.edges.setdefault(c, set()).add(what)
                return
            f = f.f_back

    def put_fills(self):
        """For each fill-once function: all it reached in this process, code and data files. Follows the recorded calls
        and, since a call is recorded once per context, names defined in the same file."""
        for codes in list(self.edges.values()):     # every code object known, so that a unit has all its parts
            for c in codes:
                if not isinstance(c, str):
                    self.resolve(c)
        for unit in sorted(u for u, cls in self.lazy.items() if cls is None or cls in self.alive or not self.looked):
            ids, data, seen = set(), {}, set(self.parts[unit])
            todo = list(seen)
            while todo:
                c = todo.pop()
                if isinstance(c, str):
                    data[c] = self.blobs[c]
                    continue
                r = self.resolve(c)
                if r is not None:
                    ids.add(r[0])
                    more = self.edges.get(c, set()) | {k for n in r[2] for k in self.by_name.get((r[4], n), ())} \
                        | self.parts.get(r[0], set())       # a function and those nested in it are one unit
                    todo += more - seen
                    seen |= more
            self.put({"k": "fill", "u": unit, "s": self.set_id(ids), "d": data})

    def look(self):
        """Between two tests: the project classes that have living instances (they can carry a cache from test to test).
        As often as 2% of the time so far allows. Nothing is collected: that could change what a test sees."""
        t = time.perf_counter()
        if self.looked and self.look_s > 0.02 * (t - self.t0):
            return
        for c in {type(o) for o in gc.get_objects()} - self.types:
            self.types.add(c)
            self.alive.update(b.__qualname__ for b in c.__mro__ if b is not object)
        self.looked += 1
        self.look_s += time.perf_counter() - t

    # ---- contexts -------------------------------------------------------------------------------
    def rearm(self):
        """The project functions seen since the last switch report again. Not restart_events(): that would also
        wake the events another tool (coverage) has turned off."""
        if self.kind == "sys.monitoring":
            fired, self.fired = self.fired, []
            for code in set(fired):
                self.mon.set_local_events(self.tool, code, 0)
                self.mon.set_local_events(self.tool, code, self.events)

    def push(self, ctx):
        self.stack.append(ctx)
        self.rearm()

    def pop(self):
        c = self.stack.pop()
        self.rearm()
        return c

    def shared(self, label):
        if label not in self.ctx:
            self.ctx[label] = self.new(label)
        return self.ctx[label]

    # ---- resolving code objects to units --------------------------------------------------------
    def rel(self, filename):
        r = self.files.get(filename, 0)
        if r == 0:
            p = os.path.realpath(filename) if filename and not filename.startswith("<") else ""
            r = p[len(self.root):].replace(os.sep, "/") if p.startswith(self.root) and not p.startswith(self.libs) \
                and "/site-packages/" not in p and p.endswith(".py") else None
            if r is not None and not os.path.isfile(p):     # a module inside an archive: the archive is the dependency
                up = os.path.dirname(p)
                while len(up) > len(self.root) and not os.path.exists(up):
                    up = os.path.dirname(up)
                r = None
                if os.path.isfile(up):
                    with open(up, "rb") as fh:
                        self.archives[filename] = (up[len(self.root):].replace(os.sep, "/"), blob_sha(fh.read()))
            self.files[filename] = r
        if filename in self.archives:
            rel, sha = self.archives[filename]
            self.stack[-1]["data"].setdefault(rel, sha)
        return r

    def file_units(self, rel):
        fu = self.funits.get(rel)
        if fu is None:
            try:
                with open(self.root + rel, "rb") as fh:
                    fu = FileUnits(fh.read())
            except OSError:
                fu = FileUnits(b"\0missing")
            fu.id = len(self.funits)
            self.funits[rel] = fu
            self.put({"k": "file", "i": fu.id, "p": rel, "b": fu.blob})
        return fu

    def unit(self, rel, name):
        key = (rel, name)
        i = self.unit_ids.get(key)
        if i is None:
            fu = self.file_units(rel)
            i = self.unit_ids[key] = len(self.unit_ids)
            self.put({"k": "unit", "i": i, "f": fu.id, "n": name, "h": fu.units.get(name) or fu.units[MODULE]})
        return i

    def resolve(self, code):
        """(unit id, marks, names, writes) of a code object, or None when it is not the project's."""
        got = self.codes.get(code, 0)
        if got == 0:
            rel = self.rel(code.co_filename)
            if rel is None:
                got = None
            else:
                fu = self.file_units(rel)
                name = MODULE if code.co_name == MODULE else fu.at(code.co_firstlineno)
                names, writes, stack = set(), set(), [code]
                while stack:        # nested code counts with the function that holds it
                    c = stack.pop()
                    names.update(c.co_names)
                    if name != MODULE:
                        writes.update(_global_writes(c))
                    stack += [k for k in c.co_consts if hasattr(k, "co_code") and name != MODULE]
                marks = ({"clock"} if names & CLOCK else set()) | ({"random"} if names & RANDOM else set()) \
                    | ({"fs-probe"} if names & PROBE else set())
                got = (self.unit(rel, name), marks if name != MODULE else set(), names, {(rel, w) for w in writes}, rel, name)
                if name != MODULE:
                    if _memoized(fu, name):
                        got[3].add((None, name.split("#")[0].rsplit(".", 1)[-1]))
                    self.by_name.setdefault((rel, name.split("#")[0].rsplit(".", 1)[-1]), set()).add(code)
                    self.parts.setdefault(got[0], set()).add(code)
                    if name in fu.lazy():
                        self.lazy[got[0]] = fu.lazy()[name]
            self.codes[code] = got
        return got

    def close_ctx(self, c):
        """Resolve a context: its units, marks, and the shared state it filled or could read."""
        ids, names, rels, writes = set(), set(), set(), set()
        for code in list(c["codes"]):
            r = self.resolve(code)
            if r is None:
                continue
            ids.add(r[0])
            c["flags"] |= r[1]
            names |= r[2]
            rels.add(r[4])
            writes |= r[3]
        c["codes"] = set()
        c.setdefault("ids", set()).update(ids)
        for rel, w in writes:
            self.filled.setdefault(w, []).append((rel, c))
        for w in names & self.filled.keys():
            for rel, src in self.filled[w]:
                if src is not c and (rel is None or rel in rels):
                    c.setdefault("from", set()).add(id(src))
                    self.memo[id(src)] = src
        return c

    def total(self, c, seen=None):
        """A context's units with those of the contexts that filled the shared state it reads."""
        seen = set() if seen is None else seen
        if id(c) in seen:
            return set(), {}, set(), set(), set()
        seen.add(id(c))
        ids, data, env, flags, dirs = set(c.get("ids", ())), dict(c["data"]), set(c["env"]), set(c["flags"]), set(c["dirs"])
        for s in c.get("from", ()):
            a, b, e, f, d = self.total(self.memo[s], seen)
            ids |= a
            data = {**b, **data}
            env |= e
            flags |= f
            dirs |= d
        return ids, data, env, flags, dirs

    def set_id(self, ids):
        key = frozenset(ids)
        i = self.sets.get(key)
        if i is None:
            i = self.sets[key] = len(self.sets)
            s = sorted(key)
            self.put({"k": "set", "i": i, "u": [b - a for a, b in zip([0] + s, s)]})
        return i

    def emit_ctx(self, label, c):
        """A context is written once; written again only when it has grown (a wide fixture's teardown)."""
        self.close_ctx(c)
        ids, data, env, flags, dirs = self.total(c)
        sig = (len(ids), len(data), len(env), len(flags), len(dirs))
        if c.get("sig") == sig:
            return c["cid"]
        c["sig"] = sig
        self.ncid = c["cid"] = c.get("cid", getattr(self, "ncid", -1) + 1) if "cid" in c else getattr(self, "ncid", -1) + 1
        self.put({"k": "ctx", "i": c["cid"], "n": label, "s": self.set_id(ids), "d": data, "e": sorted(env),
                  "x": sorted(flags), "l": sorted(dirs), "z": sorted(ids & self.lazy.keys())})
        return c["cid"]


AUDIT = {"open", "os.listdir", "os.scandir", "socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto",
         "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty", "os.spawn", "sqlite3.connect"}


GLOBAL_OPS = tuple(dis.opmap[n] for n in ("STORE_GLOBAL", "DELETE_GLOBAL"))


def _global_writes(code):
    ops = code.co_code[::2]
    if not any(o in ops for o in GLOBAL_OPS):       # disassembling every function cost more than all the rest
        return ()
    return {i.argval for i in dis.get_instructions(code) if i.opname in ("STORE_GLOBAL", "DELETE_GLOBAL")}


def _memoized(fu, name):
    """A decorator that says cache (lru_cache, cache, cached, memoize...)."""
    for a, _, u in fu.spans:
        if u == name:
            for ln in fu.text.split("\n")[a - 1:a + 20]:
                s = ln.strip()
                if s.startswith(("def ", "async def ")):
                    return False
                if s.startswith("@") and re.search("cache|memo|once|singleton", s, re.I):
                    return True
    return False


R = None


def _safe(fn):
    """The recorder's own errors never reach a test: recording stops and the trailer says why."""
    def run(*a, **k):
        if R is None or R.error:
            return None
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            R.error = "%s: %s" % (type(e).__name__, e)
            return None
        finally:
            R.cost += time.perf_counter() - t
    return run


def _nid(nodeid):
    if R.root == R.rootdir:
        return nodeid
    f, sep, rest = nodeid.partition("::")
    return os.path.relpath(os.path.join(R.rootdir, f), R.root).replace(os.sep, "/") + sep + rest


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config, parser, args):
    global R
    if not OUT or R is not None:
        return
    owner = os.environ.get("DYETB_RECORD_OWNER")
    if owner and not os.environ.get("PYTEST_XDIST_WORKER"):
        return      # a pytest started by a test: its code belongs to that test ("subprocess")
    os.environ["DYETB_RECORD_OWNER"] = str(os.getpid())
    try:
        R = Recorder(early_config)
        R.start()
        atexit.register(_finish, None)
    except Exception as e:  # noqa: BLE001
        print("dyetb record: not recording (%s: %s)" % (type(e).__name__, e), file=sys.stderr)
        R = None


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    ctx = None
    if R is not None and not R.error and isinstance(collector, pytest.Module):
        ctx = R.shared("collect:" + _nid(collector.nodeid))
        _safe(R.push)(ctx)
    try:
        yield
    finally:
        if ctx is not None:
            _safe(R.pop)()


def pytest_collectreport(report):
    if R is not None and report.failed:
        R.collect_failed.append(_nid(report.nodeid or "."))


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session):
    if R is None:
        return

    def go():
        R.collected = len(session.items)
        for it in session.items:
            fx = []
            info = getattr(it, "_fixtureinfo", None)
            for n, defs in (getattr(info, "name2fixturedefs", None) or {}).items():
                fx += ["fixture:%s:%s:%s" % (d.scope, n, _nid(d.baseid) if d.baseid else "") for d in defs if d.scope != "function"]
            R.items[_nid(it.nodeid)] = fx
    _safe(go)()


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    pushed = False
    if R is not None and not R.error and fixturedef.scope != "function":
        label = "fixture:%s:%s:%s" % (fixturedef.scope, fixturedef.argname, _nid(fixturedef.baseid) if fixturedef.baseid else "")
        ctx = R.shared(label)
        # finalizers run last in, first out: these two bracket the fixture's own teardown, which would
        # otherwise count for whichever test happened to run last
        state = {"on": False}

        def end():
            if state.pop("on", False) and R is not None:
                _safe(R.pop)()

        def begin():
            if R is not None and not R.error:
                _safe(R.push)(ctx)
                state["on"] = True
        fixturedef.addfinalizer(end)
        _safe(R.push)(ctx)
        pushed = True
    try:
        yield
    finally:
        if pushed:
            fixturedef.addfinalizer(begin)
            _safe(R.pop)()


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    if R is None or R.error:
        yield
        return
    nid = _nid(item.nodeid)
    ctx = R.new(nid)
    _safe(R.push)(ctx)
    t0 = time.perf_counter()
    try:
        yield
    finally:
        dur = time.perf_counter() - t0
        _safe(R.pop)()
        _safe(_end_test)(nid, ctx, dur)


def pytest_runtest_logreport(report):
    if R is not None and not (os.environ.get("PYTEST_XDIST_WORKER") is None and hasattr(report, "node")):
        R.reports.setdefault(_nid(report.nodeid), []).append(report)


def _end_test(nid, ctx, dur):
    from ..plugin import _outcome
    reps = R.reports.pop(nid, [])
    runs, cur = [], []
    for r in reps:      # a retry starts with another setup report
        if r.when == "setup" and cur:
            runs.append(cur)
            cur = []
        cur.append(r)
    runs += [cur] if cur else []
    outs = ["failed" if any(getattr(r, "outcome", "") == "rerun" for r in x) else _outcome(x) for x in runs]
    R.close_ctx(ctx)
    R.put({"k": "test", "n": nid, "o": outs[-1] if outs else "unknown", "r": outs[:-1], "t": round(dur, 4),
           "c": R.emit_ctx("", ctx), "w": ["collect:" + nid.split("::", 1)[0]] + R.items.get(nid, [])})
    n = len(R.tests)
    R.tests[nid] = 1
    if R.lazy:
        R.look()
    if n % 50 == 0:
        R.fh.flush()


def pytest_sessionfinish(session, exitstatus):
    if R is not None:
        R.exit = int(exitstatus)


def pytest_unconfigure(config):
    _finish(config)


def _finish(config):
    global R
    if R is None:
        return
    r = R
    try:
        t = time.perf_counter()
        r.stop()
        if r.error is None:
            from .closure import module_deps
            for label, c in r.ctx.items():
                r.emit_ctx(label, c)
            r.emit_ctx("process", r.base)
            r.put_fills()
            module_deps(r)
        r.cost += time.perf_counter() - t
    except Exception as e:  # noqa: BLE001
        r.error = "%s: %s" % (type(e).__name__, e)
    r.put({"k": "end", "tests": len(r.tests), "collected": r.collected, "collect_failed": r.collect_failed,
           "exit": getattr(r, "exit", None), "mechanism": r.kind, "error": r.error, "ended": round(time.time(), 3),
           "own_cost_s": round(r.cost, 3)})
    r.fh.close()
    R = None
    if r.tests or not _is_controller(config):
        os.replace(r.path + ".part", r.path)
    else:       # the xdist controller runs no test
        os.unlink(r.path + ".part")


def _is_controller(config):
    return bool(getattr(getattr(config, "option", None), "dist", "no") not in ("no", None)) and "PYTEST_XDIST_WORKER" not in os.environ
