"""Which tests a tree can affect: recorded dependencies compared with the tree itself.

An observation holds for a tree when every source unit, data file and directory it depends on has the same
content there. If the execution of a test is a function of those (the dependency model), it then takes the same
path to the same outcome. `base` is not needed for that: a stale observation just matches less often.

Models for code that runs at import ("<module>" units):
  module  any change to a module's import-time code affects every test whose process imported it through the
          test's own import closure
  names   the changed module-level bindings are worked out; a test is affected when code it ran (or import-time
          code in its closure) names one of them. Statements that bind nothing, and anything not
          understood, count as in `module`. Assumes modules are not enumerated (dir, vars, __dict__) to
          find the new names; units that do so are treated as naming everything."""
import ast
import json
import os

from .inputs import Tree, git, is_global, old_units
from .units import MODULE

ENUM = {"__dict__", "vars", "dir", "globals", "locals", "getmembers", "__subclasses__", "iter_modules", "walk_packages"}


# import-time calls, decorators and bases known to do nothing but build the value they return
PURE = {"property", "staticmethod", "classmethod", "abstractmethod", "cached_property", "lru_cache", "cache", "wraps", "dataclass",
        "contextmanager", "asynccontextmanager", "overload", "final", "override", "total_ordering", "setter", "getter", "deleter",
        "fixture", "parametrize", "skipif", "skip", "xfail", "usefixtures", "getLogger", "compile", "TypeVar", "ParamSpec", "NewType",
        "namedtuple", "field", "frozenset", "set", "dict", "list", "tuple", "int", "float", "str", "bytes", "bool", "len", "range", "object",
        "Path", "PurePath", "join", "dirname", "abspath", "resolve", "timedelta", "Decimal", "partial", "itemgetter", "attrgetter",
        "MappingProxyType", "OrderedDict", "defaultdict", "deque", "Counter", "count", "Lock", "RLock", "sentinel", "format", "split",
        "strip", "lower", "upper", "encode", "sorted", "min", "max", "sum", "zip", "map", "filter", "cast", "keys", "values", "items"}
PURE_BASES = {"object", "ABC", "Protocol", "Generic", "NamedTuple", "TypedDict", "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag",
              "BaseException", "Warning", "dict", "list", "tuple", "str", "int", "float", "set", "type"}


def _last(n):
    while isinstance(n, (ast.Call, ast.Subscript)):
        n = n.func if isinstance(n, ast.Call) else n.value
    return n.attr if isinstance(n, ast.Attribute) else n.id if isinstance(n, ast.Name) else "?"


# standard library modules whose functions and classes only compute a value when called
PURE_MODULES = {"ipaddress", "re", "math", "cmath", "decimal", "fractions", "datetime", "string", "struct", "operator", "itertools", "functools", "collections",
                "textwrap", "uuid", "base64", "binascii", "hashlib", "statistics", "numbers", "enum", "dataclasses", "typing", "types", "json", "calendar", "pathlib",
                "html", "colorsys", "unicodedata", "fnmatch", "keyword", "heapq", "bisect", "graphlib", "zoneinfo", "urllib.parse", "contextvars", "time"}


def _plain_data(c):
    """A dataclass that does nothing but hold its fields: making one has no other effect."""
    return not c.bases and not c.keywords and len(c.decorator_list) == 1 and _last(c.decorator_list[0]) == "dataclass" and not any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("__") for n in c.body) and all(
        _last(x) in PURE for n in c.body if isinstance(n, (ast.Assign, ast.AnnAssign)) for x in ast.walk(n) if isinstance(x, ast.Call))


def _pure_names(tree):
    """(module names, function names) by which a file knows PURE_MODULES. A name it also binds otherwise is left out."""
    mods, funcs, bound, plain = {}, set(), set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name in PURE_MODULES:
                    mods[a.asname or a.name] = a.name
                else:
                    bound.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                k = a.asname or a.name
                if n.module in PURE_MODULES and not n.level:
                    funcs.add(k)
                elif n.module == "urllib" and a.name == "parse" and not n.level:
                    mods[k] = "urllib.parse"
                else:
                    bound.add(k)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            (plain if isinstance(n, ast.ClassDef) and _plain_data(n) and n.name not in plain else bound).add(n.name)
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            bound.add(n.id)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
    return {m for m in mods if m.split(".")[0] not in bound}, (funcs | plain) - bound


def _pure_call(x, known):
    if _last(x) in PURE:
        return True
    f = x.func
    if isinstance(f, ast.Name):
        return f.id in known[1]
    return isinstance(f, ast.Attribute) and (ast.unparse(f.value) in known[0] or isinstance(f.value, ast.Name) and f.value.id in known[1])


def _acts(n, registering, known=((), ())):
    """An import-time definition that can do more than bind its name: an unknown decorator, a call, a base
    class that may register its subclasses."""
    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return any(_last(d) not in PURE for d in n.decorator_list) or any(
            isinstance(x, ast.Call) and not _pure_call(x, known) for x in ast.walk(n.args))
    if isinstance(n, ast.ClassDef):
        return bool(n.keywords) or any(_last(d) not in PURE for d in n.decorator_list) or any(
            not (_last(b) in PURE_BASES or _last(b).endswith(("Error", "Exception"))) and (registering or isinstance(b, ast.Call)) for b in n.bases)
    return any(isinstance(x, (ast.Call, ast.NamedExpr, ast.Await)) and (not isinstance(x, ast.Call) or not _pure_call(x, known)) for x in ast.walk(n))


def bindings(fu, registering=True):
    """{name: hash} of a module's import-time statements, and the hashes of those that bind no simple name."""
    from .units import _h
    out, opaque, known = {}, [], _pure_names(fu.tree)

    def sig(n):
        return ast.dump(n)

    def func(n):
        c = [ast.dump(n.args), [ast.dump(d) for d in n.decorator_list], type(n).__name__, ast.dump(n.returns) if n.returns else ""]
        return _h([str(c)])

    def add(name, h, n=None):
        if n is not None and _acts(n, registering, known):     # its effect may reach beyond its name
            opaque.append(_h([name, h]))
        out[name] = _h([out.get(name, ""), h])

    def visit(body, prefix):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                add(prefix + n.name, func(n), n)
            elif isinstance(n, ast.ClassDef):
                head = [ast.dump(x) for x in n.bases + n.keywords + n.decorator_list]
                add(prefix + n.name, _h(head), n)
                visit(n.body, prefix + n.name + ".")
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                ts = n.targets if isinstance(n, ast.Assign) else [n.target]
                flat = [x for t in ts for x in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t])]
                if all(isinstance(x, ast.Name) for x in flat):
                    for x in flat:
                        add(prefix + x.id, _h([sig(n)]), n)
                else:
                    opaque.append(_h([prefix, sig(n)]))
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    if a.name == "*":
                        opaque.append(_h([prefix, sig(n)]))
                    else:
                        add(prefix + (a.asname or a.name.split(".")[0]),
                            _h(["import", str(getattr(n, "module", None)), str(getattr(n, "level", 0)), a.name]))
            elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) or isinstance(n, ast.Pass):
                if prefix == "" and n is body[0]:
                    add("__doc__", _h([sig(n)]))
            else:
                opaque.append(_h([prefix, sig(n)]))
    visit(fu.tree.body, "")
    return out, opaque


class Impact:
    def __init__(self, index, root, head=None, model="names", env=None):
        self.ix, self.root, self.model = index, os.path.abspath(root), model
        self.tree = Tree(self.root, head)
        self.db = index.db
        self.env = self._env(env)
        self.why, self.dirty, self._sets, self._revs, self.names = {}, set(), {}, {}, {}
        self.paths = dict(self.db.execute("SELECT id, p FROM path"))
        self.unit = {i: (self.paths[p], n, h, b) for i, p, n, h, b in self.db.execute("SELECT id, path, name, h, blob FROM unit")}
        self._compare()

    def _env(self, env):
        """latest: the newest in the index. current: this interpreter's, with the options it was last recorded with; then
        what is installed is known, and a changed dependency list alone changes nothing."""
        self.current, self.options = env == "current", []
        rows = [(i, e, json.loads(j)) for i, e, j in self.db.execute("SELECT id, eid, json FROM env ORDER BY last DESC")]
        if self.current:
            from .envid import environment
            here = environment(self.root)
            self.current = here["packages_known"]
            rows = [r for r in rows if r[2].get("base") == here["base"]]
        elif env not in (None, "latest"):
            rows = [r for r in rows if r[1] == env]
        if not rows:
            return None
        self.options = rows[0][2].get("options") or []
        return rows[0][0]

    def _compare(self):
        """The units whose content here differs from what was recorded, and why."""
        by = {}
        for i, (p, n, h, b) in self.unit.items():
            by.setdefault(p, []).append((i, n, h, b))
        self.refine = {}         # dirty "<module>" unit id -> the unit ids that name a changed binding
        diffs = {}
        for p, us in by.items():
            hb = self.tree.blob(p)
            for i, n, h, b in us:
                if hb is not None and hb == b:
                    continue
                fu = self.tree.units(p) if hb is not None else None
                if fu is not None and fu.units.get(n) == h:
                    continue
                self.dirty.add(i)
                self.why[i] = {"file": p, "unit": n, "change": "changed" if fu is not None and n in fu.units else "removed"}
                if n == MODULE and self.model == "names" and fu is not None and fu.ok:
                    if (p, b) not in diffs:
                        diffs[(p, b)] = self._names_changed(p, b, fu)
                    if diffs[(p, b)] is not None:
                        self.refine[i] = diffs[(p, b)]
        if self.refine:
            self._naming()

    def _names_changed(self, p, blob, new):
        old = old_units(self.tree.store, blob)
        if old is None or not old.ok:
            return None
        if not hasattr(self, "_reg"):       # can a class of this project act when it is subclassed?
            marks = (b"__init_subclass__", b"__subclasses__", b"metaclass=", b"type)")
            self._reg = any(m in (self.tree.raw(q) or b"") for q in self.tree.blobs if q.endswith(".py") for m in marks)
        (a, ao), (b, bo) = bindings(old, True), bindings(new, True)
        if ao != bo and not self._reg and self._project_bases(old) and self._project_bases(new):
            (a, ao), (b, bo) = bindings(old, False), bindings(new, False)
        if ao != bo:
            return None         # a statement that is not a simple binding changed
        ch = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
        for k in ch:            # an added import of a project module runs it
            if self._imports_project(new, k) and k not in a:
                return None
        out = set()
        for k in ch:
            parts = k.split(".")
            out.add(parts[-1])
            if len(parts) > 1:      # a class body's names are also read without being written: operators,
                out.add(parts[-2])  # getattr with a computed name, base classes, metaclasses
        return frozenset(out)

    def _project_bases(self, fu):
        """Every base class named in the file is defined somewhere in the project (a library's may register)."""
        if not hasattr(self, "_classes"):
            import re
            rx = re.compile(rb"^\s*class\s+(\w+)", re.M)
            self._classes = {c.decode() for q in self.tree.blobs if q.endswith(".py") for c in rx.findall(self.tree.raw(q) or b"")}
        return all(_last(b) in self._classes or _last(b) in PURE_BASES or _last(b).endswith(("Error", "Exception"))
                   for n in ast.walk(fu.tree) if isinstance(n, ast.ClassDef) for b in n.bases)

    def _imports_project(self, fu, name):
        for n in ast.walk(fu.tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    if (a.asname or a.name.split(".")[0]) == name:
                        if getattr(n, "level", 0):
                            return True
                        top = (getattr(n, "module", None) or a.name).split(".")[0]
                        if any(q == top + ".py" or q.startswith(top + "/") or ("/" + top + "/") in q or q.endswith("/" + top + ".py")
                               for q in self.tree.blobs):
                            return True
        return False

    def _naming(self):
        """Grow each changed-name set through import-time code that uses it, then find the units naming it."""
        allnames = set().union(*self.refine.values())
        files = [p for p in self.tree.blobs if p.endswith(".py")]
        texts = {p: self.tree.raw(p) or b"" for p in files}
        uid = {}
        for i, (p, n, h, b) in self.unit.items():
            uid.setdefault((p, n), []).append(i)
        grown = {}
        for names in set(self.refine.values()):
            cur, frontier, units, opaque = set(names), set(names), set(), set()
            while frontier:
                raw = [n.encode() for n in frontier]
                nxt = set()
                for p in files:
                    if not any(n in texts[p] for n in raw):
                        continue
                    fu = self.tree.units(p)
                    for u in fu.referring(frontier):
                        units.update(uid.get((p, u), ()))
                        if u == MODULE:
                            more = self._module_uses(fu, frontier)
                            if more is None:
                                opaque.update(uid.get((p, MODULE), ()))
                            else:
                                nxt |= more
                frontier = nxt - cur
                cur |= frontier
                if len(cur) > 400:      # everything is connected: no gain from names
                    units = None
                    break
            grown[names] = None if units is None else (frozenset(units), frozenset(opaque))
        enum = set()
        for p in files:
            if any(e.encode() in texts[p] for e in ENUM):
                for u in self.tree.units(p).referring(ENUM):
                    if u != MODULE:
                        enum.update(uid.get((p, u), ()))
        self.names = {i: None if grown[n] is None else (grown[n][0] | enum, grown[n][1]) for i, n in self.refine.items()}
        self.changed_names = sorted(allnames)

    def _module_uses(self, fu, names):
        """Names bound by import-time statements that mention `names`; None when such a statement binds nothing."""
        if fu.tree is None:
            return None
        out = set()

        def hit(n):
            return any((isinstance(x, ast.Name) and x.id in names) or (isinstance(x, ast.Attribute) and x.attr in names)
                       or (isinstance(x, ast.alias) and (x.name.split(".")[-1] in names))
                       or (isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value in names) for x in ast.walk(n))

        def visit(body):
            for n in body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if any(hit(x) for x in n.decorator_list + [n.args]):
                        out.add(n.name)
                elif isinstance(n, ast.ClassDef):
                    if any(hit(x) for x in n.bases + n.keywords + n.decorator_list):
                        out.add(n.name)
                    visit(n.body)
                elif isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        if a.name.split(".")[-1] in names and a.asname:
                            out.add(a.asname)
                elif hit(n):
                    ts = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AnnAssign) else []
                    if not ts or not all(isinstance(t, ast.Name) for t in ts):
                        return False
                    if all(t.id == "__all__" for t in ts):
                        continue
                    out.update(t.id for t in ts)
            return True
        ok = [visit(fu.tree.body)]
        return out if all(x is not False for x in ok) else None

    # ---- one observation ------------------------------------------------------------------------
    def set(self, i):
        if i not in self._sets:
            ids = frozenset(self.ix.set(i))
            self._sets[i] = (ids, ids & self.dirty)
        return self._sets[i]

    def deps(self, own, shared):
        """[reason] why the code this observation ran is not the code here; [] when it is."""
        (a, ad), (b, bd) = self.set(own), self.set(shared)
        out = []
        for i in ad | bd:
            nm = self.names.get(i) if i in self.names else None
            if i in self.refine and nm is not None:
                units, opaque = nm
                hit = any(self.unit[k][1] != MODULE for k in a & units) or ((a | b) & opaque) or (b & units and self._shared_runs(b & units))
                if not hit:
                    continue
                w = dict(self.why[i], names=sorted(self.refine[i])[:5], change="names used by code the test ran")
                out.append(w)
            else:
                out.append(self.why[i])
        return out

    def _shared_runs(self, ids):
        """Functions run by a shared context (a fixture, collection) that name a changed binding."""
        return any(self.unit[i][1] != MODULE for i in ids)

    def tree_delta(self, run):
        """Files added and removed since the revision an observation was recorded on; None if not known."""
        rev, dirty, extra = run
        if not rev or (dirty and extra is None):
            return None
        if run not in self._revs:
            out = git(self.root, "ls-tree", "-r", "-z", "--name-only", rev)
            if out is None:
                self._revs[run] = None
            else:
                more = json.loads(extra) if extra else {"added": [], "gone": []}
                old = ({p for p in out.split("\0") if p} | set(more["added"])) - set(more["gone"])
                now = set(self.tree.blobs) - self.tree.ignored
                self._revs[run] = (now - old, old - now)
        return self._revs[run]

    def files(self, aux, run, deps_ids):
        """[reason] from data files, directory listings, probes and new modules."""
        out = []
        for p, b in aux["d"].items():
            if b == "written":
                continue
            if self.tree.blob(p) != b and not (b == "absent" and self.tree.blob(p) is None):
                out.append({"file": p, "change": "data file changed"})
        delta = self.tree_delta(run)
        if delta is None:
            if aux["l"] or "fs-probe" in aux["x"]:
                out.append({"change": "looks at the file system, and the recorded tree is not known"})
            return out
        added, removed = delta
        for d in aux["l"]:
            hit = next((p for p in added | removed if os.path.dirname(p) == ("" if d == "." else d)), None)
            if hit:
                out.append({"file": hit, "change": "added or removed in a folder the test lists"})
        if "fs-probe" in aux["x"]:
            hit = next((p for p in sorted(added | removed) if not p.endswith(".py")), None)
            if hit:
                out.append({"file": hit, "change": "added or removed, and the test asks whether files exist"})
        return out

    def new_modules(self, run):
        """Added Python files that unchanged code could now import: {unit ids that name them}, and conftest folders."""
        delta = self.tree_delta(run)
        if delta is None:
            return None
        key = ("new", run)
        if key not in self._revs:
            names, dirs = set(), set()
            for p in delta[0]:
                if p.endswith(".py"):
                    b = os.path.basename(p)
                    if b in ("conftest.py", "__init__.py"):
                        dirs.add(os.path.dirname(p))
                    elif not b.startswith("test_"):
                        names.add(b[:-3])
            units = set()
            if names:
                uid = {}
                for i, (p, n, h, _) in self.unit.items():
                    uid.setdefault((p, n), []).append(i)
                old = delta[0]
                for p in self.tree.blobs:
                    if p.endswith(".py") and p not in old:
                        raw = self.tree.raw(p) or b""
                        if any(n.encode() in raw for n in names):
                            fu = self.tree.units(p)
                            if _imports_any(fu, names):
                                for u in fu.referring(names):
                                    units.update(uid.get((p, u), ()))
            self._revs[key] = (units, dirs)
        return self._revs[key]

    def global_changes(self, recorded):
        now = self._globals()
        part = (lambda v: (v or ":").split(":")[0]) if self.current else (lambda v: v)
        return sorted(p for p in now.keys() | recorded.keys() if part(now.get(p)) != part(recorded.get(p)))

    def _globals(self):
        if not hasattr(self, "_g"):
            self._g = self.tree.globals()
        return self._g


def _imports_any(fu, names):
    if fu.tree is None:
        return True
    for n in ast.walk(fu.tree):
        if isinstance(n, ast.Import) and any(set(a.name.split(".")) & names for a in n.names):
            return True
        if isinstance(n, ast.ImportFrom) and (set((n.module or "").split(".")) & names or any(a.name in names for a in n.names)):
            return True
        if isinstance(n, ast.Attribute) and n.attr == "import_module" or isinstance(n, ast.Name) and n.id in ("import_module", "__import__"):
            return True
    return False


UNSEEN = {"subprocess": "starts another process, whose code is not recorded", "reads-git": "reads the repository's git data",
          "capture-error": "the recorder could not read an event of this test"}
NOT_REUSABLE = {**UNSEEN, "network": "uses the network", "database": "opens a database file", "clock": "project code it ran reads the clock",
                "random": "project code it ran uses random values", "external-file": "reads a file outside the repository",
                "writes-repo": "writes files in the repository", "fs-probe": "asks whether files exist (existence is not recorded)"}
BENIGN_ENV = {"PYTEST_CURRENT_TEST", "HOME", "PATH", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "LC_CTYPE", "LANGUAGE", "PYTHONPATH",
              "PYTHONUTF8", "PYTHONOPTIMIZE", "PYTHONWARNINGS", "PYTHONDEVMODE", "PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "COLUMNS", "LINES", "TERM", "NO_COLOR", "FORCE_COLOR", "PY_COLORS", "PYTHONHASHSEED", "TZ"}


def judge_all(imp, purpose="select"):
    """{test: verdict} for every recorded test. verdict: {"verdict": "unaffected" | "affected" | "unknown", "code", "reasons"}.
    purpose "reuse" asks for more: a pass, the same environment, a trusted record, no input the model leaves out."""
    db, out = imp.db, {}
    runs = {i: r for i, *r in db.execute("SELECT id, rev, dirty, extra, globals, trust, run_id FROM run")}
    aux = {i: json.loads(j) for i, j in db.execute("SELECT id, json FROM aux")}
    envs = {i: json.loads(j) for i, j in db.execute("SELECT id, json FROM env")}
    gl = {}
    rows = {}
    for r in db.execute("SELECT t.n, t.flips, o.env, o.own, o.shared, o.aux, o.outcome, o.run, o.complete, o.passes, o.started "
                        "FROM obs o JOIN test t ON t.id=o.test ORDER BY o.started DESC"):
        rows.setdefault(r[0], []).append(r[1:])
    memo = {}
    for n, obs in rows.items():
        best = None
        for flips, env, own, shared, ax, outcome, run, complete, passes, started in obs:
            v = None
            rev, dirty, extra, globs, trust, run_id = runs[run]
            at = (rev, dirty, extra)
            a = aux[ax]
            if env != imp.env:
                v = ("unknown", "other-environment", [{"change": "recorded in another environment"}])
            elif not complete:
                v = ("unknown", "incomplete-record", [{"change": "the recording run was interrupted or could not see all code"}])
            else:
                if globs not in gl:
                    gl[globs] = imp.global_changes(json.loads(globs))
                if gl[globs]:
                    v = ("unknown", "configuration-changed", [{"file": p, "change": "configuration or dependency file"} for p in gl[globs][:5]])
            if v is None:
                bad = sorted(set(a["x"]) & UNSEEN.keys())
                if bad:
                    v = ("unknown", "unseen-input", [{"flag": b, "change": UNSEEN[b]} for b in bad])
            if v is None:
                k = (own, shared, ax, at)
                if k not in memo:
                    why = imp.deps(own, shared) + imp.files(a, at, None)
                    nm = imp.new_modules(at)
                    if nm is not None and nm[0] and (imp.set(own)[0] | imp.set(shared)[0]) & nm[0]:
                        why.append({"change": "a new module has a name that code of this test imports"})
                    memo[k] = why
                why = list(memo[k])
                nm = imp.new_modules(at)
                if nm is not None:
                    f = n.split("::", 1)[0]
                    d = next((d for d in nm[1] if not d or f.startswith(d + "/")), None)
                    if d is not None:
                        why.append({"file": (d + "/" if d else "") + "conftest.py or __init__.py", "change": "added over this test"})
                if n.split("::", 1)[0] not in imp.tree.blobs:
                    v = ("removed", "removed", [])
                elif why:
                    v = ("affected", "dependency-changed", why[:5])
                elif nm is None:        # a module added since could be picked up by unchanged code
                    v = ("unknown", "recorded-tree-unknown", [{"change": "the recorded revision is not in this clone", "rev": rev}])
                elif outcome not in ("passed", "xfailed", "skipped"):
                    v = ("unknown", "last-outcome-" + outcome.replace(" ", "-"), [{"change": "its last run on this code did not pass"}])
                elif flips:
                    v = ("unknown", "unreliable", [{"change": "it has given different outcomes on the same code"}])
                else:
                    v = ("unaffected", "dependencies-unchanged", [])
                    if purpose == "reuse":
                        v = _reusable(a, outcome, trust, dirty, envs[env]) or v
            rank = {"unaffected": 0, "affected": 2, "unknown": 1, "removed": 1}[v[0]]
            if best is None or rank < best[0]:
                best = (rank, v, run_id, rev)
            if rank == 0:
                break
        out[n] = {"verdict": best[1][0], "code": best[1][1], "reasons": best[1][2], "recorded": {"run": best[2], "rev": best[3]}}
    return out


def _reusable(a, outcome, trust, dirty, env):
    bad = sorted(set(a["x"]) & NOT_REUSABLE.keys())
    if bad:
        return ("unknown", "input-outside-model", [{"flag": b, "change": NOT_REUSABLE[b]} for b in bad])
    if outcome != "passed":
        return ("unknown", "not-a-pass", [{"change": "recorded as %s" % outcome}])
    names = [e for e in a["e"] if e not in BENIGN_ENV and e not in env.get("vars", {})]
    if names:
        return ("unknown", "undeclared-environment", [{"env": e, "change": "reads this variable"} for e in names[:5]])
    if trust != "signed" and not ALLOW_UNSIGNED[0]:
        return ("unknown", "unsigned-record", [{"change": "the record has no valid signature"}])
    if dirty:
        return ("unknown", "dirty-tree", [{"change": "recorded on a tree with uncommitted changes"}])
    if not env.get("packages_known", True):
        return ("unknown", "packages-unknown", [{"change": "the installed packages could not be listed"}])
    return None


ALLOW_UNSIGNED = [False]
__all__ = ["Impact", "judge_all", "is_global"]
