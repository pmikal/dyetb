"""Module-level dependencies of each test file: the project files its import runs (its static import closure
and that of the conftest.py files over it), and the modules this process loaded that no import statement explains
(imported by name, by a plugin): every test of the process may depend on those. An import inside a function
counts only for the tests that ran the function: one `imp` line per such function."""
import os
import sys

from .units import MODULE


def module_deps(r):
    from ..imports import ImportGraph
    root = r.root.rstrip(os.sep)
    dirs = {""} | {os.path.relpath(p, root).replace(os.sep, "/") for p in map(os.path.realpath, filter(os.path.isdir, sys.path))
                   if (p + os.sep).startswith(r.root) and p != root and "site-packages" not in p}
    loaded = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        rel = r.rel(f) if isinstance(f, str) else None
        if rel:
            loaded.add(rel)
    # and those a test loaded and dropped again, or whose import failed half way
    loaded |= {rel for rel, name in r.unit_ids if name == MODULE and rel in r.funits and rel.endswith(".py")}
    tests = sorted({n.split("::", 1)[0] for n in r.tests})
    # collected files whose tests all run elsewhere (another shard) explain what they import too
    others = {c.split(":", 1)[1].split("::", 1)[0] for c in r.ctx if c.startswith("collect:")} - set(tests)

    def over(t):
        d = os.path.dirname(t)
        while True:
            for n in ("conftest.py", "__init__.py"):
                yield (d + "/" if d else "") + n
            if not d:
                return
            d = os.path.dirname(d)

    # a module this process did not load had no part in it, not even as a way to another
    files = loaded | set(tests) | others | {p for t in {os.path.dirname(t) + "/x" if "/" in t else "x" for t in [*tests, *others]}
                                            for p in over(t) if os.path.isfile(r.root + p)}
    g = ImportGraph(root, sorted(dirs), only=files,
                    parsed=r.specs)
    top, inner = {}, {}         # file -> files its import runs; (file, function) -> files its call imports
    for rel in g.edges:
        fu, by = r.source(rel), {}
        for spec, u in zip(fu.specs(), fu.where()) if fu is not None else ():
            by.setdefault(u, []).append(spec)
        top[rel] = g._imports_of(rel, specs=by.pop(MODULE, []))
        for u, specs in by.items():
            inner[(rel, u)] = g._imports_of(rel, specs=specs)
    memo = {}

    def spread(start, edges):
        seen, todo = set(start), list(start)
        while todo:
            for b in edges.get(todo.pop(), ()):
                if b not in seen:
                    seen.add(b)
                    todo.append(b)
        return seen

    def forward(rel):
        if rel not in memo:
            memo[rel] = spread([rel], top) & loaded     # a module not loaded in this process had no effect on it
        return memo[rel]
    own = {t: set().union(*(forward(p) for p in [t, *(p for p in over(t) if p in g.edges)])) for t in tests}
    explained = spread({p for t in [*tests, *others] for p in [t, *(p for p in over(t) if p in g.edges)]}, g.edges)
    orphan = loaded - explained
    # what importing a module ran beyond its own statements (`X = load()`): whichever test file imported it first, every
    # test that has the module depends on that
    ran = {}
    for rel, c in r.imports.items():
        r.close_ctx(c)
        r.absorb(c)
        ran[rel] = c["ids"], {"d": c["data"], "e": c["env"], "x": c["flags"]}
    if r.kind != "sys.monitoring":      # not known by import: all that a module's own code reached
        roots = {}
        for code, got in list(r.codes.items()):
            if got is not None and (got[5] == MODULE or got[5].startswith("pytest_")):
                roots.setdefault(got[4], set()).add(code)
        ran = {rel: r.reach(codes) for rel, codes in roots.items()}

    def put(line, deps):
        ids, d, e, x = {r.unit(m, MODULE) for m in deps}, {}, set(), set()
        for m in deps & ran.keys():
            more, facts = ran[m]
            ids |= more
            d.update(facts["d"])
            e |= facts["e"]
            x |= facts["x"]
        r.put({**line, "s": r.set_id(ids), "d": d, "e": sorted(e), "x": sorted(x)})
    for t, deps in own.items():
        put({"k": "mods", "f": t, "orphans": len(orphan)}, deps | orphan)
    same = {}
    for (rel, u), to in inner.items():
        if (rel, u) in r.unit_ids:      # else nothing ran it
            deps = frozenset().union(*(forward(p) for p in to))
            if deps:
                same.setdefault(deps, []).append((rel, u))
    for deps, us in same.items():
        put({"k": "imp", "u": sorted(r.unit_ids[u] for u in us)}, deps)
