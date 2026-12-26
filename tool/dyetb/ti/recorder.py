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
is then only read. A context that names such a function or global also depends on all the filling function
reached in the process. A function that looks at a container or attribute and fills it (`if k not in self.cache: ...`) counts with all it
has reached so far in the process. An object changed by one function and read by another is not seen (contract, limits)."""
import atexit
import copy
import dis
import gc
import json
import os
import sys
import sysconfig
import threading
import time

import pytest

from . import CONTRACT, RECORD_FORMAT
from .units import MODULE, FileUnits, ParseCache, blob_sha

OUT, META = os.environ.get("DYETB_RECORD_OUT"), os.environ.get("DYETB_RECORD_META")
CLOCK = {"time", "time_ns", "monotonic", "perf_counter", "now", "utcnow", "today", "localtime", "gmtime"}
RANDOM = {"random", "randint", "randrange", "choice", "choices", "shuffle", "sample", "uniform", "uuid1", "uuid4",
          "urandom", "token_hex", "token_bytes", "token_urlsafe", "default_rng", "rand", "randn"}
PROBE = {"exists", "is_file", "is_dir", "isfile", "isdir", "stat", "lstat", "getmtime", "getsize", "access"}
CO_GENERATED = "<"
_frame, _clock = sys._getframe, time.perf_counter       # a test may replace these


class Recorder:
    def __init__(self, config):
        self.root = os.path.realpath(os.environ.get("DYETB_RECORD_ROOT") or str(config.invocation_params.dir)) + os.sep
        self.rootdir = os.path.realpath(str(config.rootpath)) + os.sep
        self.worker = os.environ.get("PYTEST_XDIST_WORKER", "")
        self.error = None
        self.files, self.funits, self.unit_ids, self.sets, self.ctx = {}, {}, {}, {}, {}
        self.codes, self.filled, self.ncid = {}, {}, -1
        self.fired, self.archives = [], {}
        self.watch, self.births, self.makers, self.sure = {}, {}, set(), set()
        self.alive, self.types, self.looked, self.look_s = set(), set(), 0, 0.0
        self.edges, self.lazy, self.by_name, self.blobs, self.parts = {}, {}, {}, {}, {}
        self.stack = []
        self.tests, self.reports, self.items = {}, {}, {}
        self.kind = "none"
        self.busy = threading.local()
        self.cost, self.t0 = 0.0, _clock()
        self.collected, self.collect_failed = 0, []
        name = "%s-%s-%d.jsonl" % (os.environ.get("DYETB_RECORD_RUN", "run"), self.worker or "main", os.getpid())
        os.makedirs(OUT, exist_ok=True)
        self.path = os.path.join(OUT, name)
        self.fh = open(self.path + ".part", "w", encoding="utf-8")
        from .envid import environment
        self.libs = tuple(os.path.realpath(p) + os.sep for p in {
            sysconfig.get_paths()[k] for k in ("stdlib", "platstdlib", "purelib", "platlib")} | {sys.prefix, sys.base_prefix})
        self.std = tuple(sysconfig.get_paths()[k].replace(os.sep, "/") + "/" for k in ("stdlib", "platstdlib"))
        self.tmp = tuple({os.path.realpath(p) + os.sep for p in ("/tmp", "/var/tmp", os.environ.get("TMPDIR", "/tmp"))})
        self.put({"k": "head", "format": RECORD_FORMAT, "contract": CONTRACT, "worker": self.worker, "pid": os.getpid(),
                  "started": round(time.time(), 3), "meta": json.loads(META or "{}"), "env": environment(self.root, config.invocation_params.args)})
        self.parsed = ParseCache(os.path.join(self.root, ".dyetb", "cache", "parsed-%d.%d.json" % sys.version_info[:2]))
        self.seq = {}       # what was seen, in the order of first sight
        self.importing, self.imports, self.hooks = 0, {}, self.new("hooks")
        self.base = self.new("process")
        self.stack = [self.base]

    def put(self, d):
        self.fh.write(json.dumps(d, separators=(",", ":")) + "\n")

    def new(self, name):
        return {"name": name, "serial": object(), "old": set(), "codes": set(), "data": {}, "env": set(), "flags": set(), "dirs": set()}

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

                # frame 0 is the handler, 1 is quiet()'s, 2 the project's function
                def on_find(code, offset):
                    if code in env:
                        mon.set_local_events(self.tool, code, ev.PY_START)
                    elif self.rel(code.co_filename) is not None:
                        self.stack[-1]["codes"].add(code)
                        self.called(code, _frame(2).f_back)
                        if code.co_name == MODULE:      # what runs until it returns is part of importing it
                            mon.set_local_events(self.tool, code, ev.PY_RETURN)
                            self.importing += 1
                            self.rearm()
                            return disable
                        self.fired.append(code)
                        mon.set_local_events(self.tool, code, self.events)
                        self.watched(code)
                    return disable

                def on_run(code, offset):
                    if code in env:
                        try:
                            k = _frame(2).f_locals.get("key")
                            if self.wanted_env():
                                k = k if isinstance(k, str) else "?"
                                self.stack[-1]["env"].add(k)
                                self.called(("e", k), _frame(2))
                        except Exception:  # noqa: BLE001
                            self.stack[-1]["env"].add("?")
                        return None
                    if code in self.watch:      # every call counts: which object is it about?
                        c = self.stack[-1]
                        if code not in c["codes"]:
                            c["codes"].add(code)
                            self.called(code, _frame(2).f_back)
                        self.whose(code, _frame(2))
                        return None
                    self.stack[-1]["codes"].add(code)
                    self.fired.append(code)
                    self.called(code, _frame(2).f_back)
                    return disable
                def on_return(code, offset, value):
                    self.importing = max(0, self.importing - 1)
                    c = self.imports.get(self.files.get(code.co_filename))
                    if c is not None:
                        c["until"] = len(self.seq)
                    self.rearm()
                    return disable
                def quiet(cb):
                    """An error in here would surface in the test. None, not DISABLE: the function reports again next time."""
                    def run(*a):
                        try:
                            return cb(*a)
                        except Exception:  # noqa: BLE001
                            self.stack[-1]["flags"].add("capture-error")
                    return run
                mon.register_callback(self.tool, ev.PY_RETURN, quiet(on_return))
                for t, cb in ((self.find, quiet(on_find)), (self.tool, quiet(on_run))):
                    mon.register_callback(t, ev.PY_START, cb)
                    mon.register_callback(t, ev.PY_RESUME, cb)
                mon.set_events(self.find, self.events)
        elif sys.gettrace() is None:
            self.kind = "sys.settrace"

            def tr(frame, event, arg):
                try:
                    self.stack[-1]["codes"].add(frame.f_code)
                    if self.rel(frame.f_code.co_filename) is not None:
                        self.called(frame.f_code, frame.f_back)
                except Exception:  # noqa: BLE001
                    self.stack[-1]["flags"].add("capture-error")
            self.tr = tr
            threading.settrace(tr)
            sys.settrace(tr)
        sys.addaudithook(self.audit)

    def wanted_env(self):
        """A read by the project or a library, not by pytest or this recorder themselves."""
        f = _frame(4)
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
                self.flag(c, "network")
            elif event == "sqlite3.connect":
                if str(args[0]) not in (":memory:", "") and not os.path.realpath(str(args[0])).startswith(self.tmp):
                    self.flag(c, "database")
            elif not self.own_errand():
                self.flag(c, "subprocess")
        except Exception:  # noqa: BLE001  (an unreadable event: the context is not fully known)
            self.stack[-1]["flags"].add("capture-error")
        finally:
            self.busy.on = False

    def own_errand(self):
        """A process that cannot run project code: started by a library while that library itself is imported, or by the
        standard library to learn about the machine (platform, ctypes.util)."""
        f = _frame(2)
        while f is not None:
            n = f.f_code.co_filename.replace(os.sep, "/")
            if n.startswith("<frozen importlib") or n.endswith(("/ctypes/util.py", "/platform.py")) and n.startswith(self.std):
                return True
            if self.files.get(f.f_code.co_filename) is not None:
                return False
            f = f.f_back
        return False

    def flag(self, c, name):
        c["flags"].add(name)
        self.called(("x", name), _frame(1))

    def pytest_calls(self):
        f = _frame(1)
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
            if rel.startswith((".git/", ".dyetb/", ".pytest_cache/", "pytest-cache-files-", ".hypothesis/")):
                if rel.startswith(".git/"):
                    self.flag(c, "reads-git")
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
                f = _frame(1)
                self.called(("d", rel), f)
        elif not p.startswith(self.libs) and not p.startswith(self.tmp) and not self.pytest_calls():
            self.flag(c, "external-file")

    def called(self, what, f):
        """Remember which project function reached `what`: a code object, or ("d", file), ("e", variable), ("x", flag)."""
        self.seq.setdefault(what, len(self.seq))
        start = f
        for _ in range(25):
            if f is None:
                break
            c = f.f_code
            if self.files.get(c.co_filename) is not None:
                if what is not c:
                    self.edges.setdefault(c, set()).add(what)
                break
            f = f.f_back
        else:
            f = None
        if self.importing > 0 or len(self.stack) == 1:
            self.outside(what, start, f)

    def outside(self, what, f, near):
        """What runs in no test of its own: it belongs to the module being imported, wherever that import was started from;
        else, before and between tests, to all tests (a conftest's hooks)."""
        while self.importing > 0 and f is not None:
            if f.f_code.co_name == MODULE and self.files.get(f.f_code.co_filename) is not None:
                self.credit(self.imports.setdefault(self.files[f.f_code.co_filename], self.new("import")), what)
                return
            f = f.f_back
        if len(self.stack) == 1 and (near is not None or not isinstance(what, tuple)):
            self.credit(self.hooks, what)

    def credit(self, c, what):
        if not isinstance(what, tuple):
            if what.co_name != MODULE:
                c["codes"].add(what)
        elif what[0] == "d":
            c["data"].setdefault(what[1], self.blobs[what[1]])
        else:
            c["env" if what[0] == "e" else "flags"].add(what[1])

    def watched(self, code):
        """First sight of a function: must each of its calls be looked at? The methods that keep a cache on their own
        object, and the constructors of such classes and their bases."""
        name = code.co_qualname
        if "." not in name or "<" in name:
            return
        was, self.busy.on = getattr(self.busy, "on", False), True      # reading the source here is not the test's doing
        try:
            fu = self.file_units(self.rel(code.co_filename))
            cls = fu.lazy().get(name)
            if cls:
                n = cls.rsplit(".", 1)[-1]
                self.makers.update([n] + fu.bases().get(n, []))
                self.watch[code] = "use"
            elif name.endswith(".__init__"):
                self.watch[code] = "birth" if name.split(".")[-2] in self.makers else "later"
            if code in self.watch:
                self.whose(code, _frame(3))
        finally:
            self.busy.on = was

    def whose(self, code, frame):
        """Note an object's birth, or that a method with a cache runs on an object from before this context. An object whose
        birth was not seen (a dataclass, a copy) is taken for an old one if its class is seen alive between tests."""
        what, c = self.watch[code], self.stack[-1]
        if not code.co_argcount:
            return
        i = id(frame.f_locals.get(code.co_varnames[0]))
        if what == "use":
            born = self.births.get(i)
            if born is not c["serial"]:
                c["old"].add(code)
                if born is not None:
                    self.sure.add(code)
        elif what == "birth" or code.co_qualname.split(".")[-2] in self.makers:
            self.births[i] = c["serial"]

    def reach(self, codes, until=None):
        """(unit ids, facts) of all these functions reached in this process. Follows the recorded calls and, since a call is
        recorded once per context, names defined in the same file. A module they imported counts, not what its import ran:
        closure.py adds that. until: leave out what was first seen later than this (an import cannot depend on it)."""
        ids, facts, seen = set(), {"d": {}, "e": set(), "x": set()}, set(codes)
        todo = list(seen)
        while todo:
            c = todo.pop()
            if isinstance(c, tuple):
                if c[0] == "d":
                    facts["d"][c[1]] = self.blobs[c[1]]
                else:
                    facts[c[0]].add(c[1])
                continue
            r = self.resolve(c)
            if r is None:
                continue
            ids.add(r[0])
            if r[5] == MODULE and c not in codes:
                continue
            facts["x"] |= r[1]
            more = set(self.edges.get(c, ()))
            if r[5] != MODULE:
                more |= {k for n in r[2] for k in self.by_name.get((r[4], n), ())} | self.parts.get(r[0], set())
            if until is not None:
                more = {k for k in more if self.seq.get(k, -1) < until}
            todo += more - seen
            seen |= more
        return ids, facts

    def absorb(self, c):
        """What filled the shared state that an import read, as far as it had run when the import ended, becomes its own.
        What later calls of the same functions reach does not concern it."""
        until = c.get("until")
        ids, facts = self.reach({k for u in c["uses"] for k in self.parts.get(u, ()) if until is None or self.seq.get(k, -1) < until}, until)
        c["ids"] |= ids
        c["data"] = {**facts["d"], **c["data"]}
        c["env"] |= facts["e"]
        c["flags"] |= facts["x"]
        c["uses"] = set()

    def put_fills(self):
        """For each function that fills shared state: all it reached in this process, code, files, variables and flags."""
        for codes in list(self.edges.values()):     # every code object known, so that a unit has all its parts
            for c in codes:
                if not isinstance(c, tuple):
                    self.resolve(c)
        sure = {self.resolve(c)[0] for c in self.sure}
        units = sure | {u for u, cls in self.lazy.items() if cls is None or cls in self.alive or not self.looked}
        for unit in sorted(units.union(*self.filled.values())):
            ids, facts = self.reach(self.parts[unit])
            self.put({"k": "fill", "u": unit, "s": self.set_id(ids), "d": facts["d"], "e": sorted(facts["e"]), "x": sorted(facts["x"])})

    def look(self):
        """Between two tests: the project classes that have living instances (they can carry a cache from test to test).
        As often as 2% of the time so far allows. Nothing is collected: that could change what a test sees."""
        t = _clock()
        if self.looked and self.look_s > 0.02 * (t - self.t0):
            return
        for c in {type(o) for o in gc.get_objects()} - self.types:
            self.types.add(c)
            self.alive.update(b.__qualname__ for b in c.__mro__ if b is not object)
        self.looked += 1
        self.look_s += _clock() - t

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
        if len(self.stack) == 1:
            self.importing = 0      # no import is under way here; one that failed never returned
        self.stack.append(ctx)
        self.rearm()

    def pop(self):
        c = self.stack.pop()
        if c["name"].startswith("collect:"):
            c["until"] = len(self.seq)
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
                    fu = copy.copy(self.parsed.get(fh.read()))      # its own number per path: two files can have one content
            except OSError:
                fu = FileUnits(b"\0missing")
            fu.id = len(self.funits)
            self.funits[rel] = fu
            self.put({"k": "file", "i": fu.id, "p": rel, "b": fu.blob})
        return fu

    def source(self, rel):
        """The FileUnits of a file, without writing it to the record; None if there is no such file."""
        if rel in self.funits:
            return self.funits[rel]
        try:
            with open(self.root + rel, "rb") as fh:
                return self.parsed.get(fh.read())
        except OSError:
            return None

    def specs(self, rel):
        fu = self.source(rel)
        return None if fu is None else fu.specs()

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
                    if name in fu.memoized():
                        got[3].add((None, name.split("#")[0].rsplit(".", 1)[-1]))
                    self.by_name.setdefault((rel, name.split("#")[0].rsplit(".", 1)[-1]), set()).add(code)
                    self.parts.setdefault(got[0], set()).add(code)
                    if name in fu.lazy():
                        self.lazy[got[0]] = fu.lazy()[name]
            self.codes[code] = got
        return got

    def close_ctx(self, c):
        """Resolve a context: its units, marks, and (`uses`) the functions that may have filled shared state it reads:
        fill-once functions it ran, memoized functions it names, writers of module globals it names."""
        ids, uses = c.setdefault("ids", set()), c.setdefault("uses", set())
        names, rels = set(), set()
        for code in list(c["codes"]):
            r = self.resolve(code)
            if r is None:
                continue
            ids.add(r[0])
            c["flags"] |= r[1]
            names |= r[2]
            rels.add(r[4])
            for w in r[3]:
                self.filled.setdefault(w[1], {})[r[0]] = w[0]
            if r[0] in self.lazy and (self.lazy[r[0]] is None or code in c["old"] or self.kind != "sys.monitoring"):
                uses.add(r[0])
        c["codes"] = set()
        for w in names & self.filled.keys():
            uses.update(u for u, rel in self.filled[w].items() if rel is None or rel in rels)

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
        if "until" in c:
            self.absorb(c)
        sig = tuple(len(c[k]) for k in ("ids", "uses", "data", "env", "flags", "dirs"))
        if c.get("sig") == sig:
            return c["cid"]
        c["sig"] = sig
        if "cid" not in c:
            self.ncid += 1
            c["cid"] = self.ncid
        self.put({"k": "ctx", "i": c["cid"], "n": label, "s": self.set_id(c["ids"]), "d": c["data"], "e": sorted(c["env"]),
                  "x": sorted(c["flags"]), "l": sorted(c["dirs"]), "z": sorted(c["uses"])})
        return c["cid"]


AUDIT = {"open", "os.listdir", "os.scandir", "socket.connect", "socket.getaddrinfo", "socket.bind", "socket.sendto",
         "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.fork", "os.forkpty", "os.spawn", "sqlite3.connect"}


GLOBAL_OPS = tuple(dis.opmap[n] for n in ("STORE_GLOBAL", "DELETE_GLOBAL"))


def _global_writes(code):
    ops = code.co_code[::2]
    if not any(o in ops for o in GLOBAL_OPS):       # disassembling every function cost more than all the rest
        return ()
    return {i.argval for i in dis.get_instructions(code) if i.opname in ("STORE_GLOBAL", "DELETE_GLOBAL")}


R = None


def _safe(fn):
    """The recorder's own errors never reach a test: recording stops and the trailer says why."""
    def run(*a, **k):
        if R is None or R.error:
            return None
        t = _clock()
        try:
            return fn(*a, **k)
        except Exception as e:  # noqa: BLE001
            R.error = "%s: %s" % (type(e).__name__, e)
            return None
        finally:
            R.cost += _clock() - t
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
    t0 = _clock()
    try:
        yield
    finally:
        dur = _clock() - t0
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
        t = _clock()
        r.stop()
        if r.error is None:
            from .closure import module_deps
            for label, c in r.ctx.items():
                r.emit_ctx(label, c)
            r.emit_ctx("process", r.base)
            r.emit_ctx("hooks", r.hooks)
            r.put_fills()
            module_deps(r)
            r.parsed.save()
        r.cost += _clock() - t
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
