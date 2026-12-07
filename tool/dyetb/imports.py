"""Which test files reach a changed module through imports.

A static import graph of the project (the copy), read with `ast`; no code is run.
 - narrow: test files that import the changed module directly (by name, or `from pkg import mod`)
 - wide:   test files that import it directly or through other project modules, including the
           package `__init__.py` files Python runs on the way
 - a test file that imports no project module at all is always in the wide set (it can only
   reach project code in a way the graph cannot see)
 - a conftest.py that reaches the changed module (directly or not) brings in every test file
   under its folder, in both sets (pytest loads it for those files)
Imports inside functions count too. What this cannot see: imports by string (importlib,
entry points, `pytest_plugins`), and code reached without importing its module. That is why a
"no test noticed" verdict is never given from the narrow set alone.
"""
import ast
import os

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


class ImportGraph:
    def __init__(self, root, import_dirs=("",)):
        """root: the copy. import_dirs: folders (relative) that are on sys.path ("" = root)."""
        self.root = root
        self.files = list(_py_files(root))
        self.mod_to_file = {}
        self.file_to_mods = {}
        dirs = sorted(set(import_dirs), key=len, reverse=True)
        for rel in self.files:
            names = _module_names(rel, dirs)
            self.file_to_mods[rel] = names
            for n in names:
                self.mod_to_file.setdefault(n, rel)
        self.edges = {rel: self._imports_of(rel) for rel in self.files}
        self.rev = {}
        for a, bs in self.edges.items():
            for b in bs:
                self.rev.setdefault(b, set()).add(a)

    def _resolve(self, name):
        """Files run when `name` is imported: the module and every parent package __init__."""
        out, parts = set(), name.split(".")
        for i in range(1, len(parts) + 1):
            f = self.mod_to_file.get(".".join(parts[:i]))
            if f:
                out.add(f)
        return out

    def _imports_of(self, rel, top_only=False):
        try:
            with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
        except (SyntaxError, UnicodeDecodeError, ValueError, OSError):
            return set()
        own = self.file_to_mods.get(rel) or [""]
        pkg = own[0] if rel.endswith("__init__.py") else own[0].rpartition(".")[0]
        out = set()
        for node in (_module_level(tree) if top_only else ast.walk(tree)):
            if isinstance(node, ast.Import):
                for a in node.names:
                    out |= self._resolve(a.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = pkg.split(".") if pkg else []
                    base = base[:len(base) - (node.level - 1)] if node.level > 1 else base
                    mod = ".".join(base + ([node.module] if node.module else []))
                else:
                    mod = node.module or ""
                if mod:
                    out |= self._resolve(mod)
                for a in node.names:   # `from pkg import mod` imports the submodule
                    if a.name != "*" and (mod + "." + a.name if mod else a.name) in self.mod_to_file:
                        out.add(self.mod_to_file[mod + "." + a.name if mod else a.name])
        out.discard(rel)
        return out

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
