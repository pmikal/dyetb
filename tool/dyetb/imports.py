"""Which test files reach a changed module through imports.

A static import graph of the project (the copy), read with `ast`; no code is run.
 - narrow: test files that import the changed module directly (by name, or `from pkg import mod`)
 - wide:   test files that import it directly or through other project modules, including the
           package `__init__.py` files Python runs on the way
 - a test file that imports no project module at all is always in the wide set (it can only
   reach project code in a way the graph cannot see)
 - a conftest.py that reaches the changed module (directly or not) brings in every test file
   under its folder, in both sets (pytest loads it for those files)
Imports inside functions count too. Imports by name (`importlib.import_module`, `__import__`) count when
the names can be read from the source: a string, a loop over a list or tuple of strings, or a module-level
name bound to one, joined into the name with an f-string or `+` (`import_module(f".{m}", __name__)`). The
others are recorded as unresolved dynamic imports (ImportGraph.dynamic), with the package prefix when one is
known; a survivor such an import could reach is "not certain" (check.py). What this cannot see: entry
points, `pytest_plugins`, and code reached without importing its module. That is why a "no test noticed"
verdict is never given from the narrow set alone.
"""
import ast
import hashlib
import json
import os
import threading

from .gitdiff import is_test_path
from .workspace import IGNORE_DIRS


def _py_files(root):
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and not d.startswith("."))
        for f in sorted(files):
            if f.endswith(".py"):
                yield os.path.relpath(os.path.join(dirpath, f), root).replace(os.sep, "/")


def _module_names(rel, import_dirs):
    """Dotted names under which `rel` can be imported, one per import directory that contains it."""
    out = []
    for d in import_dirs:
        if d and not (rel == d or rel.startswith(d + "/")):
            continue
        sub = rel[len(d) + 1:] if d else rel
        parts = sub[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts and all(p.isidentifier() for p in parts):
            out.append(".".join(parts))
    return out


def _module_level(tree):
    """Nodes run when the module is imported: everything outside function bodies (class bodies,
    `if`, `try` and `with` blocks at module level run; a function's body does not)."""
    todo = list(tree.body)
    while todo:
        n = todo.pop()
        yield n
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        todo.extend(ast.iter_child_nodes(n))


SPEC_VERSION = "2"      # the parsed-imports store (SpecStore) keys entries by this and the file's content


def _strings(node, env):
    """The strings an expression can be, as (values, prefix): values a list when every one is known from
    the source, else None and prefix the known start of the name ("" if none)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value], node.value
    if isinstance(node, ast.Name):
        v = env.get(node.id)
        return (list(v), "") if v is not None else (None, "")
    parts = None
    if isinstance(node, ast.JoinedStr):
        parts = [v.value if isinstance(v, ast.FormattedValue) else v for v in node.values]
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [node.left, node.right]
    if parts is None:
        return None, ""
    vals, prefix, known = [""], "", True
    for p in parts:
        got, pre = _strings(p, env)
        if got is None:
            if known:
                prefix = (vals[0] if len(vals) == 1 else "") + pre
            known = False
            continue
        if known:
            vals = [a + b for a in vals for b in got][:500]
    return (vals, vals[0]) if known else (None, prefix)


def _lit(node, env):
    """A literal the names of a dynamic import can come from: ("strs", [str]) for a list, tuple or set of
    strings, ("rows", [[str or None]]) for one of tuples (the columns of a loop over them), a name bound to
    one, or two of them joined with +; None otherwise."""
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _lit(node.left, env), _lit(node.right, env)
        if a and b and a[0] == b[0]:
            return (a[0], a[1] + b[1])
        return None
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)) or not node.elts:
        return None
    if all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return ("strs", [e.value for e in node.elts])
    rows = []
    for e in node.elts:
        if not isinstance(e, (ast.Tuple, ast.List)) or not all(isinstance(x, ast.Constant) for x in e.elts):
            return None
        rows.append([x.value if isinstance(x.value, str) else None for x in e.elts])
    return ("rows", rows)


def _bind(target, value, env):
    """Bind a loop or comprehension target to a literal's values in env (or unbind it)."""
    names = [target] if isinstance(target, ast.Name) else list(target.elts) if isinstance(target, (ast.Tuple, ast.List)) else []
    for n in names:
        if isinstance(n, ast.Name):
            env.pop(n.id, None)
    if value is None:
        return
    kind, vals = value
    if isinstance(target, ast.Name) and kind == "strs":
        env[target.id] = ("strs", vals)
    elif isinstance(target, (ast.Tuple, ast.List)) and kind == "rows":
        for i, n in enumerate(target.elts):
            col = [r[i] for r in vals if i < len(r)]
            if isinstance(n, ast.Name) and col and all(isinstance(c, str) for c in col):
                env[n.id] = ("strs", col)


def _assigns(body, env):
    """Names bound to literals by plain assignments in these statements (a name bound twice keeps both)."""
    for n in body:
        for m in ast.walk(n) if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else ():
            if isinstance(m, ast.Assign) and len(m.targets) == 1 and isinstance(m.targets[0], ast.Name):
                v = _lit(m.value, env)
                if v is None and isinstance(m.value, ast.Constant) and isinstance(m.value.value, str):
                    v = ("strs", [m.value.value])
                if v is not None:
                    old = env.get(m.targets[0].id)
                    env[m.targets[0].id] = (v[0], old[1] + v[1]) if old and old[0] == v[0] else v


def _parametrized(fn, env):
    """The argument values pytest.mark.parametrize gives a test function, as literals."""
    out = {}
    for d in fn.decorator_list:
        if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr == "parametrize"
                and len(d.args) >= 2):
            continue
        a0 = d.args[0]
        names = ([x.strip() for x in a0.value.split(",")] if isinstance(a0, ast.Constant) and isinstance(a0.value, str)
                 else [e.value for e in a0.elts if isinstance(e, ast.Constant)] if isinstance(a0, (ast.List, ast.Tuple)) else [])
        v = _lit(d.args[1], env)
        if not names or v is None:
            continue
        if len(names) == 1 and v[0] == "strs":
            out[names[0]] = v
        elif v[0] == "rows":
            for i, n in enumerate(names):
                col = [r[i] for r in v[1] if i < len(r)]
                if col and all(isinstance(c, str) for c in col):
                    out[n] = ("strs", col)
    return out


def _dynamic(tree, top, out, lines):
    """Imports by name: importlib.import_module(name[, package]) and __import__(name). A name read from
    the source becomes an ordinary spec; any other is [top_level, prefix, -1, [line, anchored]] (level -1:
    unresolved; prefix: the known start of the name, maybe relative; anchored: relative to this module)."""
    module_env = {}
    _assigns(tree.body, module_env)
    calls = {}          # id(call) -> the names in scope with literal values

    def visit(node, env):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = dict(env)
            inner.update(_parametrized(node, env))
            _assigns(node.body, inner)
            for c in node.body:
                visit(c, inner)
            return
        if isinstance(node, (ast.For, ast.AsyncFor)):
            inner = dict(env)
            _bind(node.target, _lit(node.iter, env), inner)
            for c in node.body + node.orelse:
                visit(c, inner)
            visit(node.iter, env)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            inner = dict(env)
            for g in node.generators:
                _bind(g.target, _lit(g.iter, inner), inner)
            for c in ([node.elt] if hasattr(node, "elt") else [node.key, node.value]):
                visit(c, inner)
            return
        if isinstance(node, ast.Call):
            calls[id(node)] = env
        for c in ast.iter_child_nodes(node):
            visit(c, env)
    visit(tree, module_env)
    last = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        if name not in ("import_module", "__import__"):
            continue
        lines += [last] * (len(out) - len(lines))
        last = node.lineno
        env = {k: v[1] for k, v in calls.get(id(node), module_env).items() if v[0] == "strs"}
        vals, prefix = _strings(node.args[0], env)
        anchor = None           # import_module(".x", package): relative names need the package
        if name == "import_module" and len(node.args) > 1:
            a = node.args[1]
            if isinstance(a, ast.Name) and a.id in ("__name__", "__package__"):
                anchor = "self"
            elif isinstance(a, ast.Constant) and isinstance(a.value, str):
                anchor = a.value
        for kw in node.keywords:
            if kw.arg == "package" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                anchor = kw.value.value
            elif kw.arg == "package" and isinstance(kw.value, ast.Name) and kw.value.id in ("__name__", "__package__"):
                anchor = "self"
        t = id(node) in top
        if vals is None:
            if prefix.startswith(".") and isinstance(anchor, str) and anchor != "self":
                prefix = anchor + prefix
            out.append([t, prefix, -1, [node.lineno, prefix.startswith(".") and anchor == "self"]])
            continue
        for v in vals:
            if v.startswith("."):
                level = len(v) - len(v.lstrip("."))
                rest = v[level:]
                if anchor == "self":
                    out.append([t, rest or None, level, []])
                elif isinstance(anchor, str):
                    base = anchor.split(".")
                    base = base[:len(base) - (level - 1)] if level > 1 else base
                    out.append([t, None, 0, [".".join(base + ([rest] if rest else []))]])
                else:
                    out.append([t, v, -1, [node.lineno, False]])
            elif v:
                out.append([t, None, 0, [v]])
    lines += [last] * (len(out) - len(lines))


def _specs(source, tree=None, lines=None):
    """The import statements of a module, before resolving them: [top_level, module or None,
    level, names]. top_level: run when the module is imported (outside function bodies). Imports by
    name are included (_dynamic); level -1 marks one whose name is not known.
    lines: a list that gets the line of each."""
    tree = tree or ast.parse(source)
    top = {id(n) for n in _module_level(tree)}
    out, lines = [], [] if lines is None else lines
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            lines.append(node.lineno)
        if isinstance(node, ast.Import):
            out.append([id(node) in top, None, 0, [a.name for a in node.names]])
        elif isinstance(node, ast.ImportFrom):
            out.append([id(node) in top, node.module, node.level, [a.name for a in node.names]])
    if "import_module" in source or "__import__" in source:       # most files: nothing to look for
        _dynamic(tree, top, out, lines)
    return out


class SpecStore:
    """Parsed import statements by file content, kept between runs (the import graph's cache):
    parsing every file of a large repo is most of the graph's time, and few files change."""

    def __init__(self, path):
        self.path, self.data, self.new, self.lock = path, {}, 0, threading.Lock()
        if path:
            try:
                with open(path) as fh:
                    self.data = json.load(fh)
            except (OSError, ValueError):
                self.data = {}

    def get(self, sha):
        return self.data.get(sha)

    def put(self, sha, specs):
        with self.lock:
            self.data[sha] = specs
            self.new += 1

    def save(self, keep=None):
        """Write the store; keep: the content hashes still in use (others are dropped)."""
        if not self.path or not self.new:
            return
        data = self.data if keep is None else {k: v for k, v in self.data.items() if k in keep}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = "%s.%d.%d.tmp" % (self.path, os.getpid(), threading.get_ident())
            with open(tmp, "w") as fh:
                json.dump(data, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass


class ImportGraph:
    def __init__(self, root, import_dirs=("",), store=None, deadline=None, only=None, parsed=None):
        """root: the copy. import_dirs: folders (relative) that are on sys.path ("" = root).
        store: a SpecStore, so files parsed on an earlier run are not parsed again.
        deadline: raises budget.BudgetEnded when it passes while files are read. only: look at these files alone.
        parsed: a function from a path to its _specs or None, for files already parsed elsewhere."""
        from . import budget
        self.root = root
        self.store, self.known = store, parsed
        self.files = list(_py_files(root)) if only is None else sorted(only)
        self.sha = {}
        self.parsed = self.reused = 0
        self._specs = {}
        for i, rel in enumerate(self.files):
            if i % 200 == 0:
                budget.check(deadline, "reading the imports of every file")
            self._specs[rel] = self._read(rel)
        self.mod_to_file = {}
        self.file_to_mods = {}
        dirs = sorted(set(import_dirs), key=len, reverse=True)
        for rel in self.files:
            names = _module_names(rel, dirs)
            self.file_to_mods[rel] = names
            for n in names:
                self.mod_to_file.setdefault(n, rel)
        self.edges = {rel: self._imports_of(rel) for rel in self.files}
        # imports by a name the source does not give: [{"file", "line", "prefix"}]; prefix: the dotted start
        # every module it can load has ("" if any module)
        self.dynamic = []
        for rel in self.files:
            own = self.file_to_mods.get(rel) or [""]
            for top, prefix, level, names in self._specs.get(rel) or ():
                if level != -1:
                    continue
                line, anchored = names[0], names[1]
                p = prefix or ""
                if p.startswith("."):
                    k = len(p) - len(p.lstrip("."))
                    if anchored and own[0]:
                        base = own[0].split(".")
                        base = base[:len(base) - (k - 1)] if k > 1 else base
                        p = ".".join(base) + "." + p[k:]
                    else:
                        p = ""
                self.dynamic.append({"file": rel, "line": line, "prefix": p})
        self.rev = {}
        for a, bs in self.edges.items():
            for b in bs:
                self.rev.setdefault(b, set()).add(a)
        self._top = {}
        if store is not None:
            store.save(keep=set(self.sha.values()))

    def _read(self, rel):
        have = self.known(rel) if self.known is not None else None
        if have is not None:
            return have
        try:
            with open(os.path.join(self.root, rel), "rb") as fh:
                raw = fh.read()
        except OSError:
            return []
        h = SPEC_VERSION + "-" + hashlib.sha256(raw).hexdigest()[:20]
        self.sha[rel] = h
        got = self.store.get(h) if self.store is not None else None
        if got is not None:
            self.reused += 1
            return got
        try:
            got = _specs(raw.decode("utf-8"))
        except (SyntaxError, UnicodeDecodeError, ValueError):
            got = []
        self.parsed += 1
        if self.store is not None:
            self.store.put(h, got)
        return got

    def top_closure(self, rel):
        """Project files that importing `rel` runs: its module-level imports, theirs, and so on,
        with the parent packages' __init__.py on the way (rel itself not included)."""
        if rel not in self._top:
            seen, todo = set(), [rel]
            while todo:
                for b in self._imports_of(todo.pop(), top_only=True):
                    if b not in seen and b != rel:
                        seen.add(b)
                        todo.append(b)
            self._top[rel] = seen
        return self._top[rel]

    def _resolve(self, name):
        """Files run when `name` is imported: the module and every parent package __init__."""
        out, parts = set(), name.split(".")
        for i in range(1, len(parts) + 1):
            f = self.mod_to_file.get(".".join(parts[:i]))
            if f:
                out.add(f)
        return out

    def _imports_of(self, rel, top_only=False, specs=None):
        """specs: these import statements of the file alone."""
        specs = self._specs.get(rel) if specs is None else specs
        if specs is None:
            specs = self._specs[rel] = self._read(rel)
        own = self.file_to_mods.get(rel) or [""]
        pkg = own[0] if rel.endswith("__init__.py") else own[0].rpartition(".")[0]
        out = set()
        for top, module, level, names in specs:
            if top_only and not top:
                continue
            if level < 0:                             # an import by a name not known (self.dynamic)
                continue
            if module is None and not level:          # import a, import a.b
                for a in names:
                    out |= self._resolve(a)
                continue
            if level:
                base = pkg.split(".") if pkg else []
                base = base[:len(base) - (level - 1)] if level > 1 else base
                mod = ".".join(base + ([module] if module else []))
            else:
                mod = module or ""
            if mod:
                out |= self._resolve(mod)
            for a in names:   # `from pkg import mod` imports the submodule
                if a != "*" and (mod + "." + a if mod else a) in self.mod_to_file:
                    out.add(self.mod_to_file[mod + "." + a if mod else a])
        out.discard(rel)
        return out

    def dynamic_reaching(self, rel):
        """The unresolved imports by name (self.dynamic) that could load the module in `rel`: those whose
        prefix starts one of its module names (or that have no prefix), in another file."""
        mods = self.file_to_mods.get(rel) or []
        return [d for d in self.dynamic if d["file"] != rel and (not d["prefix"] or any(
            m.startswith(d["prefix"]) or (m + ".").startswith(d["prefix"]) for m in mods))]

    def top_importers(self, target):
        """Test files whose import at collection runs `target`: their module-level imports (not those
        inside a function) reach it, directly or through other modules' module-level imports, or a
        conftest.py over them does."""
        if not hasattr(self, "_top_rev"):
            self._top_rev = {}
            for a in self.files:
                for b in self._imports_of(a, top_only=True):
                    self._top_rev.setdefault(b, set()).add(a)
        seen, todo = {target}, [target]
        while todo:
            for a in self._top_rev.get(todo.pop(), ()):
                if a not in seen:
                    seen.add(a)
                    todo.append(a)
        tests = {f for f in self.files if is_test_path(f) and os.path.basename(f) != "conftest.py"}
        return self._with_conftest(seen - {target}, tests)

    def _direct_importers(self, targets):
        return {a for t in targets for a in self.rev.get(t, ())}

    def _closure(self, targets):
        seen, todo = set(targets), list(targets)
        while todo:
            for a in self.rev.get(todo.pop(), ()):
                if a not in seen:
                    seen.add(a)
                    todo.append(a)
        return seen

    def _with_conftest(self, hits, tests):
        """Add every test file under the folder of a conftest.py in `hits`."""
        out = {f for f in hits if f in tests}
        for c in hits:
            if os.path.basename(c) == "conftest.py":
                d = os.path.dirname(c)
                out |= {t for t in tests if not d or t.startswith(d + "/")}
        return out

    def importers_of(self, target):
        """Test files that import `target`, directly or through other project modules (or under a
        conftest.py that does)."""
        tests = {f for f in self.files if is_test_path(f) and os.path.basename(f) != "conftest.py"}
        return self._with_conftest(self._closure({target}) - {target}, tests)

    def select(self, changed):
        """(narrow, wide, distance) for the changed source files. distance: test file -> import hops."""
        tests = {f for f in self.files if is_test_path(f) and os.path.basename(f) != "conftest.py"
                 and (os.path.basename(f).startswith("test") or f.endswith("_test.py"))}
        targets = set(changed)
        narrow = self._with_conftest(self._direct_importers(targets), tests)
        dist, frontier, seen = {}, set(targets), set(targets)
        hop = 0
        while frontier:
            hop += 1
            nxt = set()
            for t in frontier:
                for a in self.rev.get(t, ()):
                    if a not in seen:
                        seen.add(a)
                        nxt.add(a)
                        if a in tests:
                            dist.setdefault(a, hop)
            frontier = nxt
        wide = self._with_conftest(seen - targets, tests) | narrow
        # A test file that imports no project module at all reaches project code, if at all, in a
        # way this graph cannot see (importlib, plugins, subprocess): it is always in the wide set.
        project = set(self.files)
        blind = {t for t in tests if not (self.edges.get(t, set()) & project)}
        wide |= blind
        self.blind = sorted(blind)
        for f in wide:
            dist.setdefault(f, 1 if f in narrow else 99)
        return sorted(narrow), sorted(wide), dist
