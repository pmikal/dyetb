"""Per-test coverage map: which tests run which lines (TSE §2.1: "Line level coverage ...
determines the minimal set of tests that need to be run in an attempt to kill a mutant").

One instrumented run of the whole suite in the private copy, one coverage context per test
node id (same mechanism as the Part A instrument). Only the files of interest are measured.
"""
import os
import time
from dataclasses import dataclass, field


@dataclass
class CovMap:
    clean: dict                       # nodeid -> {"outcome", "duration"}
    lines: dict                       # relpath -> {line: set(nodeids)} (test contexts only)
    import_only: dict                 # relpath -> set(lines) run only at import (no test context)
    measured_files: dict              # relpath -> abs path coverage saw
    wall: float
    startup: float                    # wall minus the sum of test durations
    run: object = None
    outside_copy: list = field(default_factory=list)   # files of interest imported from outside the copy
    collect: dict = field(default_factory=dict)        # relpath -> {line: tests} run at import (D-075)

    def tests_for(self, rel, line):
        return self.lines.get(rel, {}).get(line, set())

    def covered_lines(self, rel):
        return set(self.lines.get(rel, {}))

    def passing(self, nodeids):
        return sorted(n for n in nodeids if self.clean.get(n, {}).get("outcome") == "passed")


def read_lines(ws, data_path, rel_files, raw=False, shared=None, collect_out=None):
    """(lines, import_only, measured) from a coverage data file with one context per test.
    raw=True: import_only holds every line run outside a test, also those a test ran too.
    shared: {shared context: [test ids]} from the run (plugin.SHARED, D-074 item 3): a line run in
    a fixture's shared context counts as run by every test that fixture serves; a line run in a
    test file's collection context counts for that file's tests only if some test also runs it (D-075).
    collect_out (dict, filled): {rel: {line: tests}} for every line run outside a test (at import:
    in a collection context, whose tests are given, or in no context), so a map built in batches can
    credit them once all batches are merged (credit_collect)."""
    shared = shared or {}
    import coverage
    lines, import_only, measured = {}, {}, {}
    if os.path.exists(data_path):
        data = coverage.CoverageData(basename=data_path)
        data.read()
        by_abs = {os.path.realpath(ws.path(r)): r for r in rel_files}
        for f in data.measured_files():
            rel = by_abs.get(os.path.realpath(f))
            if rel is None:
                continue
            measured[rel] = f
            per, imp = {}, set()
            for ln, ctxs in (data.contexts_by_lineno(f) or {}).items():
                tests = {c for c in ctxs if c and not c.startswith("@")}
                for c in ctxs:
                    # fixture setup of wider scope counts for every test that uses the fixture
                    if c.startswith("@fixture:"):
                        tests.update(shared.get(c, ()))
                    elif (c == "" or c.startswith("@collect:")) and collect_out is not None:
                        collect_out.setdefault(rel, {}).setdefault(ln, set()).update(shared.get(c, ()))
                if tests:
                    # a test file's import at collection: its tests judge the line only where a test
                    # already runs it (owner's ruling D-075 item 1, option A). Lines run only at
                    # import stay import-only and are not broken (D-050)
                    for c in ctxs:
                        if c.startswith("@collect:"):
                            tests.update(shared.get(c, ()))
                    per[ln] = tests
                elif "" in ctxs or not ctxs or any(c.startswith("@collect:") for c in ctxs):
                    imp.add(ln)
            lines[rel] = per
            import_only[rel] = imp if raw else imp - set(per)
    return lines, import_only, measured


def credit_collect(lines, collect):
    """D-075 item 1 (option A), for a map merged from several runs: where some test runs a line, the
    tests of every file whose import at collection ran it judge it too. Lines no test runs stay
    import-only. Changes `lines` in place."""
    for rel, per in collect.items():
        dst = lines.get(rel)
        if not dst:
            continue
        for ln, ts in per.items():
            if ln in dst:
                dst[ln] |= set(ts)


def build(ws, rel_files, timeout=None, files=None):
    """Run the suite once in the copy, measuring rel_files. files: pytest path args (None = repo default)."""
    import coverage
    data_path = os.path.join(ws.tmp, "covmap.data")
    include = [ws.path(r) for r in rel_files]
    t0 = time.perf_counter()
    run = ws.run_pytest(files=files, timeout=timeout, cov_data=data_path, cov_include=include)
    wall = time.perf_counter() - t0
    lines, import_only, measured = read_lines(ws, data_path, rel_files, shared=run.shared)
    outside = []
    # Files of interest that tests import from somewhere else (e.g. an installed copy):
    # breaks written into the copy would not be seen. Detected and reported, never guessed.
    root = os.path.realpath(ws.root)
    for r in rel_files:
        if r in measured:
            continue
        tail = "/" + r.replace(os.sep, "/")
        tails = {tail}
        parts = r.split("/")
        for i in range(1, len(parts)):
            tails.add("/" + "/".join(parts[i:]))
        for m in run.modules.values():
            mp = os.path.realpath(m).replace(os.sep, "/")
            if not mp.startswith(root) and any(mp.endswith(t) for t in tails if t.count("/") >= 2 or t == tail):
                outside.append(r)
                break
    total = sum(t.get("duration", 0.0) for t in run.tests.values())
    return CovMap(clean=run.tests, lines=lines, import_only=import_only, measured_files=measured,
                  wall=wall, startup=max(0.0, wall - total), run=run, outside_copy=outside)
