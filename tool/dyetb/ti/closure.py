"""Module-level dependencies of each test file: the project files its import can run (its static import
closure, imports inside functions included, and the conftest.py files over it with theirs), and the modules
this process loaded that no such closure explains (imported by name, by a plugin): every test of the process
may depend on those."""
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
                    parsed=lambda p: (r.funits[p].text, r.funits[p].tree) if p in r.funits and r.funits[p].tree else None)
    memo = {}

    def forward(rel):
        if rel not in memo:
            seen, todo = {rel}, [rel]
            while todo:
                for b in g.edges.get(todo.pop(), ()):
                    if b not in seen:
                        seen.add(b)
                        todo.append(b)
            memo[rel] = seen
        return memo[rel]
    explained, own = set(), {}
    for t in tests:
        deps = set(forward(t))
        for p in over(t):
            if p in g.edges:
                deps |= forward(p)
        own[t] = deps & loaded      # a module not loaded in this process had no effect on it
        explained |= deps
    for t in others:
        explained |= forward(t)
    orphan = loaded - explained
    for t, deps in own.items():
        r.put({"k": "mods", "f": t, "s": r.set_id({r.unit(x, MODULE) for x in deps | orphan}), "orphans": len(orphan)})
