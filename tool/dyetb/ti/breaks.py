"""What the index knows that helps to judge a break, and what judging one adds to it.

An index answers two different questions about a function that a break changes:
  likely()    tests recorded as running a function of that name, whatever version of it: worth trying first. Any age
              of evidence will do, because a test that detects the break proves it by itself
  required()  tests that cannot be ruled out: all of them must have run before a surviving break may be called more
              than "survived the evaluated subset". Only answered when the index is current for this tree

mode: "none"     no usable index
      "partial"  an index of another tree, of part of the tests, or with doubts: only likely() is used
      "current"  every collected test has a complete observation in this environment whose dependencies are unchanged.
                 Tests the recorder cannot fully see (subprocess), or that did not simply pass, are never ruled out"""
import ast
import hashlib
import json
import os
import time

from . import BREAKS_FORMAT, CONTRACT, impact
from .index import Index, IndexError_, signature, unpack
from .units import MODULE, FileUnits

DEFAULT = os.path.join(".dyetb", "index.sqlite")
CLASSES = ("detected_by_existing", "detected_by_proposed", "survived_subset", "survived_complete", "uncovered", "inconclusive",
           "flaky_or_invalid")
# judge_all codes of a complete observation that still rules nothing out: such a test is run against every break
NEVER_RULED_OUT = ("unseen-input", "unreliable", "last-outcome-")
OPERATORS = ("SBR", "LCR", "ROR", "AOR", "UOI")
SLOW_WORDS = ("timeout", "deadline", "delay", "interval", "backoff", "ttl", "verbose", "debug", "trace")


class Evidence:
    def __init__(self, path, root, why=None):
        self.path, self.root, self.mode, self.why, self.ix = path, root, "none", [why] if why else [], None
        self.always, self.failing, self._units, self._rows, self._req, self.new = set(), set(), {}, None, {}, []
        if path is None:
            return
        try:
            self.ix = Index(path)
            self.mode, self.why = "partial", []
        except IndexError_ as e:
            self.why = [str(e)]

    def file_units(self, rel):
        if rel not in self._units:
            with open(os.path.join(self.root, rel), "rb") as fh:
                self._units[rel] = FileUnits(fh.read())
        return self._units[rel]

    def unit(self, rel, line):
        return self.file_units(rel).at(line)

    # ---- which index this is -----------------------------------------------------------------------
    def settle(self, collected, failed, changed):
        """Decide the mode. The cheap reasons first: reading every observation is only worth it when it can say "current"."""
        if self.ix is None:
            return
        self.collected = set(collected)
        db = self.ix.db
        no = self.why.append
        if failed:
            no("%d test files or folders failed to collect" % len(failed))
        had = {n for n, in db.execute("SELECT n FROM test")}
        self.new = [n for n in collected if n not in had]
        if self.new:
            no("%d of %d collected tests are not in it" % (len(self.new), len(self.collected)))
        for rel in changed:
            now, had = self.file_units(rel).units, {}
            for n, h in db.execute("SELECT u.name, u.h FROM unit u JOIN path p ON p.id=u.path WHERE p.p=?", (rel,)):
                had.setdefault(n, set()).add(h)
            old = sorted(n for n, hs in had.items() if now.get(n) not in hs)
            if old:
                no("%s: %s changed since it was recorded" % (rel, ", ".join(old[:3]) + (" and %d more" % (len(old) - 3) if len(old) > 3 else "")))
                break
        if self.why:
            return
        try:
            imp = impact.Impact(self.ix, self.root, None, "module", "current")
        except (ValueError, OSError) as e:
            return no("this tree could not be compared with it (%s)" % e)
        from .envid import options
        if imp.env is None or not imp.current:
            return no("nothing in it was recorded with this interpreter and these packages")
        if imp.options != options([]):
            return no("it was recorded with other pytest options (%s)" % " ".join(imp.options))
        got = impact.judge_all(imp)
        bad = {}
        for n in self.collected:
            v = got.get(n) or {"verdict": "unknown", "code": "no-observation"}
            if v["verdict"] == "unaffected":
                continue
            if v["verdict"] == "unknown" and v["code"].startswith(NEVER_RULED_OUT):
                self.always.add(n)
                if v["code"] in ("last-outcome-failed", "last-outcome-error"):
                    self.failing.add(n)
            else:
                bad[v["code"]] = bad.get(v["code"], 0) + 1
        for c in sorted(bad):
            no("%d tests: %s" % (bad[c], c))
        # a record of a tree with uncommitted changes does not say which files were new then
        used = {v["recorded"]["run"] for n, v in got.items() if n in self.collected}
        runs = [(i, d) for i, rid, d in db.execute("SELECT id, run_id, dirty FROM run") if rid in used]
        if any(d for _, d in runs):
            no("recorded on a tree with uncommitted changes")
        have = {i for i, in db.execute("SELECT run FROM outside")} if self._table("outside") else set()
        if any(i not in have for i, _ in runs):
            no("merged by an older dyetb: what ran at import is not in it")
        if not self.why:
            self.mode, self.imp = "current", imp

    def _table(self, name):
        return bool(self.ix.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())

    # ---- tests of a function -----------------------------------------------------------------------
    def _ids(self, rel, names=None):
        """Unit ids of functions of a file by name, whatever their content was."""
        q = self.ix.db.execute("SELECT u.id, u.name FROM unit u JOIN path p ON p.id=u.path WHERE p.p=?", (rel,))
        return {i for i, n in q if names is None or n in names}

    def _gone(self, rel):
        now, all_, had = self.file_units(rel).units, set(), set()
        for i, n, h in self.ix.db.execute("SELECT u.id, u.name, u.h FROM unit u JOIN path p ON p.id=u.path WHERE p.p=? AND u.name!=?", (rel, MODULE)):
            all_.add(i)
            if now.get(n) != h:
                had.add(i)
        return had or all_

    def _holding(self, ids):
        """{test: (own, obs row)} of the observations that hold one of `ids`; the newest one per test."""
        if self._rows is None:
            self._rows = self.ix.db.execute("SELECT t.n, o.own, o.shared, u.n, o.outcome, t.dur, t.flips, o.aux FROM obs o JOIN test t ON t.id=o.test "
                                            "JOIN uset u ON u.id=o.own ORDER BY o.started DESC").fetchall()
        hit = {i for i, b in self.ix.db.execute("SELECT id, b FROM uset") if not ids.isdisjoint(unpack(b))}
        out = {}
        for r in self._rows:
            if r[1] in hit or r[2] in hit:
                out.setdefault(r[0], (r[1] in hit, r))
        return out

    def ran(self, ids):
        """The tests whose newest observation says that they ran one of `ids` themselves; None: the index does not say."""
        if not self._table("ran"):
            return None
        hit = {i for i, b in self.ix.db.execute("SELECT id, b FROM uset") if not ids.isdisjoint(unpack(b))}
        new = {}
        for t, own in self.ix.db.execute("SELECT t.n, u.id FROM obs o JOIN test t ON t.id=o.test LEFT JOIN ran r ON r.obs=o.id "
                                         "LEFT JOIN uset u ON u.id=r.own ORDER BY o.started DESC"):
            new.setdefault(t, own)
        return None if None in new.values() else {t for t, own in new.items() if own in hit}

    def likely(self, wanted):
        """{(rel, unit): [test]} most likely detector first: detected a break of it before, few units, short.
        A function that is not in the index (new, renamed) gets the tests of the functions of its file that changed or went."""
        if self.ix is None:
            return {}
        ids = {k: self._ids(k[0], {k[1]}) or self._gone(k[0]) for k in wanted}
        every = set().union(*ids.values()) if ids else set()
        if not every:
            return {}
        hold = {i: set(unpack(b)) & every for i, b in self.ix.db.execute("SELECT id, b FROM uset")}
        self._holding(set())        # fills _rows
        out = {}
        for k, want in ids.items():
            det, tried = self.history(*k)
            best = {}
            for r in self._rows:
                n, own, shared, units, outcome, dur, flips, _ = r
                if n in best or n not in self.collected or not ((hold[own] | hold[shared]) & want):
                    continue
                d = det.get(n, 0)
                best[n] = (flips > 0, outcome != "passed", -min(d, 3), d == 0 and tried.get(n, 0) >= 3, not hold[own] & want,
                           units.bit_length(), dur, n)
            out[k] = sorted(best, key=best.get)
        return out

    def required(self, rel, unit):
        """(tests, None): every collected test that recorded evidence cannot rule out for a break in the body of this
        function; (None, why) when that cannot be said. More than the observations that hold the function:
         - code that ran it at import (of a test file, conftest or plugin) left its result in a module: every test
           whose process imports that module
         - a test may have found its result already there (an object filled in place by an earlier test). The code that
           decides to call it or not names it, so tests that ran any function naming it count too; and on through
           functions that keep their results (a decorator with "cache" in its name)
        Not seen: such an object behind two or more plain functions."""
        if self.mode != "current" or unit == MODULE:
            return None, "it runs at import" if unit == MODULE else "the index is not current for this tree"
        if (rel, unit) not in self._req:
            self._req[(rel, unit)] = self._required(rel, unit)
        return self._req[(rel, unit)]

    def _required(self, rel, unit):
        ids, db = self._ids(rel, {unit}), self.ix.db
        if not ids:
            return None, "no recorded test ran this function"
        todo, done = [_name(unit)], set()
        while todo:
            name = todo.pop()
            done.add(name)
            for p in self.imp.tree.blobs:
                raw = self.imp.tree.raw(p) or b"" if p.endswith(".py") else b""
                if name.encode() in raw:
                    using = self.imp.tree.units(p).referring({name}) - {MODULE}
                    ids |= self._ids(p, using)
                    kept = _cached(raw) if b"cache" in raw else ()
                    todo += {_name(u) for u in using if _name(u) in kept} - done
        for b, in db.execute("SELECT b FROM outside"):
            if not self._ids(rel, {unit}).isdisjoint(unpack(b)):
                ids |= self._ids(rel, {MODULE})
                break
        tests = set(self._holding(ids))
        aux = {i for i, j in db.execute("SELECT id, json FROM aux") if rel in json.loads(j)["d"]}      # reads the source as data
        tests |= {r[0] for r in self._rows if r[7] in aux}
        return (tests | self.always) & self.collected, None

    def body_only(self, rel, unit, broken):
        """Does the break change this one function and nothing that runs at import?"""
        a, b = self.file_units(rel).units, FileUnits(broken.encode("utf-8"))
        return b.ok and a.keys() == b.units.keys() and {n for n in a if a[n] != b.units[n]} == {unit}

    # ---- what earlier breaks showed -----------------------------------------------------------------
    def history(self, rel, unit):
        """({test: breaks of this function it detected}, {test: breaks it ran against without detecting})."""
        det, tried = {}, {}
        if self.ix is not None and self._table("brk"):
            names = dict(self.ix.db.execute("SELECT id, n FROM btest"))
            for e, d in self.ix.db.execute("SELECT e.b, d.b FROM brk k JOIN bset e ON e.id=k.ev JOIN bset d ON d.id=k.det JOIN path p ON p.id=k.path "
                                           "WHERE p.p=? AND k.unit=?", (rel, unit)):
                for t in unpack(e):
                    tried[names[t]] = tried.get(names[t], 0) + 1
                for t in unpack(d):
                    det[names[t]] = det.get(names[t], 0) + 1
        return det, tried

    def usefulness(self):
        """{operator: share of its judged breaks that no test detected}, pulled towards the overall share while few."""
        rows = []
        if self.ix is not None and self._table("brk"):
            rows = self.ix.db.execute("SELECT op, sum(cls LIKE 'survived%'), count(*) FROM brk WHERE op IS NOT NULL AND "
                                      "(cls LIKE 'survived%' OR cls LIKE 'detected%') GROUP BY op").fetchall()
        base = (sum(r[1] for r in rows) + 1) / (sum(r[2] for r in rows) + 8)
        return {op: base for op in OPERATORS} | {op: (s + 10 * base) / (n + 10) for op, s, n in rows}


def _name(unit):
    """What code that uses this function writes: its name, or the class for a method such as __init__."""
    parts = unit.split("#")[0].split(".")
    return parts[-2] if parts[-1].startswith("__") and len(parts) > 1 else parts[-1]


def _cached(raw):
    """Names of the functions of a file whose decorators say that a result is kept."""
    return {n.name for n in ast.walk(ast.parse(raw)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any("cache" in ast.unparse(d).lower() for d in n.decorator_list)}


def order(items, useful, cost):
    """Which breaks to try first when the budget may not last: [(break, statement, key...)]. One per function in turn,
    settings of time and verbosity last (few of them are worth a test), then what an operator has been worth per second."""
    seen, rank = {}, {}
    by_id = lambda x: hashlib.sha256(x[0].id.encode()).hexdigest()       # noqa: E731  (the cut-off does not pick by position)

    def dull(node):
        ts = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
        names = [getattr(t, "id", getattr(t, "attr", "")).lower() for t in ts]
        return bool(names) and all(any(w in n.split("_") for w in SLOW_WORDS) for n in names)
    worth = {x[0].id: useful.get(x[0].operator, 0.1) / max(0.05, cost(x)) for x in items}
    for x in sorted(items, key=lambda x: (-worth[x[0].id], by_id(x))):
        k = (x[0].file, x[0].func)
        rank[x[0].id] = seen[k] = seen.get(k, 0) + 1
    return sorted(items, key=lambda x: (dull(x[1]), rank[x[0].id], -worth[x[0].id], by_id(x)))


# ---- evidence files ------------------------------------------------------------------------------------
def write(folder, tool, root, rows, aside=None, stop_first=True, mode="none"):
    """One immutable file per run, merged by `dyetb merge` like the recordings. rows: dicts with id, file, line, func unit,
    hash, operator, class, why, passed, detected, confirmed, unreliable. No source text is stored."""
    from .commands import revision
    rid = "breaks-%s-%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid())
    out, tests, sets = [], {}, {}

    def put(**d):
        out.append(json.dumps(d, separators=(",", ":")))

    def sid(names):
        for n in names:
            if n not in tests:
                tests[n] = len(tests)
                put(k="t", i=tests[n], n=n)
        key = tuple(sorted(tests[n] for n in set(names)))
        if key not in sets:
            sets[key] = len(sets)
            put(k="set", i=sets[key], u=[b - a for a, b in zip((0,) + key, key)])
        return sets[key]
    put(k="breaks", format=BREAKS_FORMAT, contract=CONTRACT, run=rid, tool=tool, started=round(time.time(), 3), stop_first=stop_first,
        mode=mode, meta=dict(revision(root), ref=os.environ.get("GITHUB_REF")))
    for r in rows:
        put(k="brk", id=r["id"], p=r["file"], ln=r["line"], u=r["unit"], h=r["hash"], op=r.get("operator"), c=r["class"], y=r.get("why"), n=r.get("not_run", 0),
            e=sid(r.get("passed", ())), d=sid(r.get("detected", ())), q=sid(r.get("confirmed", ())), x=sid(r.get("unreliable", ())))
    for n, why in sorted((aside or {}).items()):
        put(k="aside", t=sid([n]), y=why)
    put(k="end", breaks=len(rows))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, rid + ".jsonl")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
    os.replace(path + ".tmp", path)
    if os.environ.get("DYETB_KEY"):
        with open(path, "rb") as fh, open(path + ".sig", "w") as sig:
            sig.write(signature(hashlib.sha256(fh.read()).hexdigest(), os.environ["DYETB_KEY"]))
    return path
