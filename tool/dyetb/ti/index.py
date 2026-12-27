"""The index: one SQLite file, merged incrementally from record files. Observations only; it never says
that a test is up to date (impact.py asks that of a given tree).

 set       a sorted list of unit ids, delta-coded varints; equal sets are stored once
 obs       test x environment x dependencies: outcome, duration, run. The newest KEEP distinct ones are kept,
           so branches that diverge do not push each other out
 test      totals per test: runs, failures, retries, and flips (another outcome on the same dependencies)
 ran       per observation: only the functions the test itself ran. `own` also holds what may have filled shared state it
           reads, which is right for choosing tests and too much for saying that a test runs a function
 outside   per run: the functions that ran outside every test (import of a test file, conftest or plugin)
 brun, brk, bset, btest, baside   breaks judged by `dyetb check` and `verify` (breaks.py): which tests ran and which detected

`ran` and the tables of the second group came later. They are added to an existing file by the next merge and a reader does without them,
so the format number stays: an older dyetb reads the file as before."""
import gzip
import hashlib
import hmac
import json
import os
import sqlite3
import time

from . import BREAKS_FORMAT, INDEX_FORMAT, RECORD_FORMAT
from .units import MODULE

KEEP = 3
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS run(id INTEGER PRIMARY KEY, sha TEXT UNIQUE, run_id TEXT, worker TEXT, rev TEXT, dirty INT, ref TEXT,
  started REAL, merged REAL, env INT, trust TEXT, complete INT, tests INT, collected INT, mechanism TEXT, cost REAL,
  wall REAL, globals TEXT, args TEXT, shard TEXT, error TEXT, extra TEXT);
CREATE TABLE IF NOT EXISTS env(id INTEGER PRIMARY KEY, eid TEXT UNIQUE, json TEXT, last REAL);
CREATE TABLE IF NOT EXISTS path(id INTEGER PRIMARY KEY, p TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS unit(id INTEGER PRIMARY KEY, path INT, name TEXT, h TEXT, blob TEXT, UNIQUE(path, name, h));
CREATE TABLE IF NOT EXISTS uset(id INTEGER PRIMARY KEY, sha BLOB UNIQUE, n INT, b BLOB);
CREATE TABLE IF NOT EXISTS aux(id INTEGER PRIMARY KEY, sha BLOB UNIQUE, json TEXT);
CREATE TABLE IF NOT EXISTS test(id INTEGER PRIMARY KEY, n TEXT UNIQUE, runs INT DEFAULT 0, fails INT DEFAULT 0,
  retries INT DEFAULT 0, flips INT DEFAULT 0, dur REAL DEFAULT 0, last_fail REAL DEFAULT 0, last REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS obs(id INTEGER PRIMARY KEY, test INT, env INT, own INT, shared INT, aux INT, outcome TEXT,
  dur REAL, run INT, started REAL, complete INT, passes INT, UNIQUE(test, env, own, shared, aux));
CREATE INDEX IF NOT EXISTS obs_test ON obs(test);
CREATE TABLE IF NOT EXISTS ran(obs INTEGER PRIMARY KEY, own INT);
CREATE TABLE IF NOT EXISTS outside(run INTEGER PRIMARY KEY, b BLOB);
CREATE TABLE IF NOT EXISTS brun(id INTEGER PRIMARY KEY, sha TEXT UNIQUE, run_id TEXT UNIQUE, tool TEXT, mode TEXT, rev TEXT, dirty INT, ref TEXT,
  started REAL, merged REAL, trust TEXT, stop_first INT, complete INT);
CREATE TABLE IF NOT EXISTS btest(id INTEGER PRIMARY KEY, n TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS bset(id INTEGER PRIMARY KEY, sha BLOB UNIQUE, n INT, b BLOB);
CREATE TABLE IF NOT EXISTS brk(id INTEGER PRIMARY KEY, run INT, bid TEXT, path INT, line INT, unit TEXT, h TEXT, op TEXT, cls TEXT, why TEXT,
  ev INT, det INT, conf INT, bad INT, gap INT, UNIQUE(run, bid));
CREATE TABLE IF NOT EXISTS baside(run INT, test INT, why TEXT, UNIQUE(run, test));
CREATE INDEX IF NOT EXISTS brk_unit ON brk(path, unit);
"""


def pack(ids):
    out, prev = bytearray(), 0
    for i in sorted(ids):
        d, prev = i - prev, i
        while d > 127:
            out.append(d & 127 | 128)
            d >>= 7
        out.append(d)
    return bytes(out)


def unpack(b):
    out, cur, shift, prev = [], 0, 0, 0
    for x in b:
        cur |= (x & 127) << shift
        if x & 128:
            shift += 7
        else:
            prev += cur
            out.append(prev)
            cur = shift = 0
    return out


class IndexError_(Exception):
    pass


class Index:
    def __init__(self, path, create=False):
        self.path = path
        if not create and not os.path.exists(path):
            raise IndexError_("no index at %s" % path)
        if create:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self.db = sqlite3.connect(path, timeout=60)
        else:       # readers never need write access (a restored CI artifact)
            self.db = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(path).replace("?", "%3f").replace("#", "%23"), uri=True, timeout=60)
        try:
            if create:
                self.db.execute("PRAGMA journal_mode=DELETE")
                self.db.executescript(SCHEMA)
                self.db.execute("INSERT OR IGNORE INTO meta VALUES('format', ?)", (str(INDEX_FORMAT),))
                self.db.commit()
            f = self.db.execute("SELECT v FROM meta WHERE k='format'").fetchone()
        except sqlite3.DatabaseError as e:
            raise IndexError_("not a dyetb index: %s (%s)" % (path, e))
        if not f or int(f[0]) != INDEX_FORMAT:
            raise IndexError_("index format %s; this dyetb reads format %d: build a new index" % (f and f[0], INDEX_FORMAT))

    def one(self, table, col, val, **more):
        r = self.db.execute("SELECT id FROM %s WHERE %s=?" % (table, col), (val,)).fetchone()
        if r:
            return r[0]
        cols = [col, *more]
        return self.db.execute("INSERT INTO %s(%s) VALUES(%s)" % (table, ",".join(cols), ",".join("?" * len(cols))),
                               (val, *more.values())).lastrowid

    def add_set(self, ids):
        b = pack(ids)
        return self.one("uset", "sha", hashlib.sha256(b).digest()[:16], n=len(ids), b=b)

    # ---- merge ----------------------------------------------------------------------------------
    def merge_file(self, path, key=None):
        """One record file, in one transaction. Returns a summary; a file merged before is a no-op."""
        raw_sha = hashlib.sha256()
        with (gzip.open if path.endswith(".gz") else open)(path, "rb") as fh:       # the content: compressed or not is the same record
            for block in iter(lambda: fh.read(1 << 20), b""):
                raw_sha.update(block)
        sha = raw_sha.hexdigest()
        trust = "signed" if key and _signed(path, sha, key) else "unsigned"
        old = self.db.execute("SELECT id, trust FROM run WHERE sha=?", (sha,)).fetchone()
        if old:
            if trust == "signed" and old[1] != "signed":
                with self.db:
                    self.db.execute("UPDATE run SET trust='signed' WHERE id=?", (old[0],))
            return {"file": path, "status": "duplicate", "tests": 0}
        head, end, bad = None, None, 0
        files, units, sets, ctxs, tests, mods, fills, imps = {}, {}, {}, {}, [], {}, {}, {}
        for d in _lines(path):
            if d is None:
                bad += 1
                continue
            k = d.get("k")
            if k == "breaks":
                return self._merge_breaks(path, sha, trust)
            if k == "head":
                head = d
                if d.get("format") != RECORD_FORMAT:
                    return {"file": path, "status": "unsupported format %s" % d.get("format"), "tests": 0}
            elif k == "file":
                files[d["i"]] = (d["p"], d["b"])
            elif k == "unit":
                units[d["i"]] = (d["f"], d["n"], d["h"])
            elif k == "set":
                cur, out = 0, []
                for x in d["u"]:
                    cur += x
                    out.append(cur)
                sets[d["i"]] = out
            elif k == "ctx":
                ctxs[d["i"]] = d
                if d["n"]:
                    ctxs[d["n"]] = d
            elif k == "test":
                tests.append(d)
            elif k == "fill":
                fills[d["u"]] = (set(sets[d["s"]]), d["d"], set(d["e"]), set(d["x"]))
            elif k == "imp":
                got = (set(sets[d["s"]]), d["d"], set(d["e"]), set(d["x"]))
                imps.update((u, got) for u in d["u"])
            elif k == "mods":
                mods[d["f"]] = d
            elif k == "end":
                end = d
        if head is None:
            return {"file": path, "status": "unreadable", "tests": 0}
        whole = end is not None and not end.get("error") and end.get("mechanism") != "none" and not bad
        meta = head.get("meta") or {}
        with self.db:
            eid = head["env"]["id"]
            env = self.one("env", "eid", eid, json=json.dumps(head["env"]), last=head["started"])
            self.db.execute("UPDATE env SET last=max(last, ?) WHERE id=?", (head["started"], env))
            run = self.db.execute(
                "INSERT INTO run(sha,run_id,worker,rev,dirty,ref,started,merged,env,trust,complete,tests,collected,mechanism,cost,wall,"
                "globals,args,shard,error,extra) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sha, meta.get("run_id"), head.get("worker"), meta.get("rev"), int(bool(meta.get("dirty", True))), meta.get("ref"),
                 head["started"], time.time(), env, trust, int(whole), len(tests), (end or {}).get("collected"),
                 (end or {}).get("mechanism"), (end or {}).get("own_cost_s"), (end["ended"] - head["started"]) if end else None,
                 json.dumps(meta.get("globals") or {}, sort_keys=True), json.dumps(head.get("args")), meta.get("shard"),
                 (end or {}).get("error") if end else "interrupted",
                 json.dumps(meta["extra"], sort_keys=True) if meta.get("extra") else None)).lastrowid
            pid = {i: self.one("path", "p", p) for i, (p, _) in files.items()}
            uid = {}
            for i, (f, n, h) in units.items():
                r = self.db.execute("SELECT id FROM unit WHERE path=? AND name=? AND h=?", (pid[f], n, h)).fetchone()
                uid[i] = r[0] if r else self.db.execute("INSERT INTO unit(path,name,h,blob) VALUES(?,?,?,?)",
                                                        (pid[f], n, h, files[f][1])).lastrowid
            cache, sid = {}, {}

            def real(ids):
                k_ = frozenset(ids)
                if k_ not in sid:
                    sid[k_] = self.add_set({uid[x] for x in k_})
                return sid[k_]
            out = {x for n, c in ctxs.items() if isinstance(n, str) and (n == "process" or n.startswith("collect:")) for x in sets[c["s"]]}
            if "process" in ctxs:       # written last: without it, what ran outside the tests is not known
                self.db.execute("INSERT OR REPLACE INTO outside VALUES(?,?)", (run, pack({uid[x] for x in out if units[x][1] != MODULE})))
            step = {id(v): v[0] & imps.keys() for v in imps.values()}
            step = {u: step[id(v)] for u, v in imps.items()}
            reach, widened = {}, {}

            def importers(u):
                """The functions with imports of their own that a call of `u` can lead to by importing, `u` included."""
                if u not in reach:
                    got, todo = {u}, [u]
                    while todo:
                        for v in step[todo.pop()] - got:
                            got.add(v)
                            todo.append(v)
                    reach[u] = frozenset(got)
                return reach[u]

            def widen(ck, base, got):
                """The shared part of a test's dependencies with what these functions import. Kept in the shared set: many
                tests have the same one."""
                k_ = (ck, got)
                if k_ not in widened:
                    ids, data, ev, fl = set(base[0]), dict(base[1]), set(base[2]), set(base[3])
                    for u in got:
                        ids |= imps[u][0]
                        data = {**imps[u][1], **data}
                        ev |= imps[u][2]
                        fl |= imps[u][3]
                    widened[k_] = (real(ids), data, ev, fl)
                return widened[k_]
            for t in tests:
                own = ctxs.get(t["c"])
                f = t["n"].split("::", 1)[0]
                wide = tuple(sorted({*t["w"], *(["hooks"] if "hooks" in ctxs else [])}))
                ck = (f, wide)
                if ck not in cache:
                    ids, data, ev, fl, dirs, miss = set(), {}, set(), set(), set(), False
                    for w in wide:
                        c = ctxs.get(w)
                        if c is None:       # a fixture not set up in this process is not a dependency, if the run ended normally
                            miss = miss or not whole
                            continue
                        ids.update(sets[c["s"]])
                        data.update(c["d"])
                        ev.update(c["e"])
                        fl.update(c["x"])
                        dirs.update(c["l"])
                        for z in c.get("z", ()):
                            if z in fills:
                                ids.update(fills[z][0])
                                data.update(fills[z][1])
                                ev |= fills[z][2]
                                fl |= fills[z][3]
                    if f in mods:
                        ids.update(sets[mods[f]["s"]])
                        data.update(mods[f]["d"])
                        ev.update(mods[f]["e"])
                        fl.update(mods[f]["x"])
                    else:
                        miss = True
                    cache[ck] = (frozenset(ids), data, ev, fl, dirs, miss, frozenset(ids & imps.keys()))
                base, dirs, miss = cache[ck][:4], cache[ck][4], cache[ck][5]
                mine, z = set(sets[own["s"]]), tuple(x for x in own.get("z", ()) if x in fills)
                ran = real(mine)
                for x in z:     # a cache found full: what filled it ran in another test
                    mine |= fills[x][0]
                sh, data, ev, fl = widen(ck, base, frozenset().union(*(importers(u) for u in cache[ck][6] | (mine & imps.keys()))))
                for x in z:
                    data, ev, fl = {**fills[x][1], **data}, ev | fills[x][2], fl | fills[x][3]
                aux = json.dumps({"d": {**data, **own["d"]}, "e": sorted(ev | set(own["e"])), "x": sorted(fl | set(own["x"])),
                                  "l": sorted(dirs | set(own["l"]))}, sort_keys=True, separators=(",", ":"))
                aid = self.one("aux", "sha", hashlib.sha256(aux.encode()).digest()[:16], json=aux)
                self._obs(t, env, real(mine), ran, sh, aid, run, head["started"], int(whole and not miss))
        return {"file": path, "status": "merged" if whole else "merged, incomplete", "tests": len(tests), "trust": trust,
                "run": meta.get("run_id"), "unreadable_lines": bad}

    def _obs(self, t, env, own, ran, shared, aux, run, started, complete):
        tid = self.one("test", "n", t["n"])
        o, fail = t["o"], t["o"] in ("failed", "error", "timed out")
        retried = len(t.get("r") or ())
        old = self.db.execute("SELECT id, outcome, started, complete, passes FROM obs WHERE test=? AND env=? AND own=? AND shared=? AND aux=?",
                              (tid, env, own, shared, aux)).fetchone()
        flip = int(bool(old and (old[1] in ("failed", "error")) != fail) or retried > 0)
        self.db.execute("UPDATE test SET runs=runs+1, fails=fails+?, retries=retries+?, flips=flips+?, "
                        "dur=CASE WHEN runs=0 THEN ? ELSE dur*0.7+?*0.3 END, last_fail=max(last_fail, ?), last=max(last, ?) WHERE id=?",
                        (int(fail), retried, flip, t["t"], t["t"], started if fail else 0, started, tid))
        if old:
            if started >= old[2]:       # a file merged out of order does not replace a newer observation
                self.db.execute("UPDATE obs SET outcome=?, dur=?, run=?, started=?, complete=max(complete, ?), passes=? WHERE id=?",
                                (o, t["t"], run, started, complete, 0 if fail else old[4] + 1, old[0]))
                self.db.execute("INSERT OR REPLACE INTO ran VALUES(?,?)", (old[0], ran))
            return
        new = self.db.execute("INSERT INTO obs(test,env,own,shared,aux,outcome,dur,run,started,complete,passes) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (tid, env, own, shared, aux, o, t["t"], run, started, complete, int(not fail))).lastrowid
        self.db.execute("INSERT OR REPLACE INTO ran VALUES(?,?)", (new, ran))
        self.db.execute("DELETE FROM obs WHERE test=? AND env=? AND id NOT IN (SELECT id FROM obs WHERE test=? AND env=? "
                        "ORDER BY complete DESC, started DESC LIMIT ?)", (tid, env, tid, env, KEEP))

    def _merge_breaks(self, path, sha, trust):
        if self.db.execute("SELECT 1 FROM brun WHERE sha=?", (sha,)).fetchone():
            return {"file": path, "status": "duplicate", "tests": 0}
        head, sets, tests, brks, aside, end, bad = {}, {}, {}, [], [], None, 0
        for d in _lines(path):
            k = d and d.get("k")
            if k == "breaks":
                head = d
                if d.get("format") != BREAKS_FORMAT:
                    return {"file": path, "status": "unsupported format %s" % d.get("format"), "tests": 0}
            elif k == "t":
                tests[d["i"]] = d["n"]
            elif k == "set":
                cur, sets[d["i"]] = 0, []
                for x in d["u"]:
                    cur += x
                    sets[d["i"]].append(cur)
            elif k == "brk":
                brks.append(d)
            elif k == "aside":
                aside.append(d)
            elif k == "end":
                end = d
            else:
                bad += 1
        whole, meta = end is not None and not bad and end["breaks"] == len(brks), head.get("meta") or {}
        old = self.db.execute("SELECT r.id, r.complete, count(k.id) FROM brun r LEFT JOIN brk k ON k.run=r.id WHERE r.run_id=? GROUP BY r.id",
                              (head["run"],)).fetchone()
        if old and (old[1], old[2]) >= (int(whole), len(brks)):     # a cut copy of a run that is here already
            return {"file": path, "status": "duplicate", "tests": 0}
        with self.db:
            if old:
                self._drop_brun(old[0])
            run = self.db.execute("INSERT INTO brun(sha,run_id,tool,mode,rev,dirty,ref,started,merged,trust,stop_first,complete) "
                                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (sha, head["run"], head.get("tool"), head.get("mode"), meta.get("rev"),
                                  int(bool(meta.get("dirty", True))), meta.get("ref"), head["started"], time.time(), trust,
                                  int(bool(head.get("stop_first"))), int(whole))).lastrowid
            tid = {i: self.one("btest", "n", n) for i, n in tests.items()}

            def real(i):
                b = pack([tid[x] for x in sets[i]])
                return self.one("bset", "sha", hashlib.sha256(b).digest()[:16], n=len(sets[i]), b=b)
            for d in brks:
                self.db.execute("INSERT OR REPLACE INTO brk(run,bid,path,line,unit,h,op,cls,why,ev,det,conf,bad,gap) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (run, d["id"], self.one("path", "p", d["p"]), d["ln"], d["u"], d["h"], d.get("op"), d["c"], d.get("y"),
                                 real(d["e"]), real(d["d"]), real(d["q"]), real(d["x"]), d.get("n", 0)))
            for d in aside:
                for x in sets[d["t"]]:
                    self.db.execute("INSERT OR REPLACE INTO baside VALUES(?,?,?)", (run, tid[x], d.get("y")))
        return {"file": path, "status": "merged" if whole else "merged, incomplete", "tests": 0, "breaks": len(brks), "trust": trust, "run": head["run"]}

    def _drop_brun(self, i):
        for t, c in (("brk", "run"), ("baside", "run"), ("brun", "id")):
            self.db.execute("DELETE FROM %s WHERE %s=?" % (t, c), (i,))

    # ---- retention ------------------------------------------------------------------------------
    def compact(self, max_age_days=30, now=None):
        """Drop observations older than the limit and everything nothing refers to any more."""
        limit = (now or time.time()) - max_age_days * 86400
        with self.db:
            self.db.execute("DELETE FROM obs WHERE started < ?", (limit,))
            self.db.execute("DELETE FROM test WHERE id NOT IN (SELECT test FROM obs) AND last < ?", (limit,))
            self.db.execute("DELETE FROM ran WHERE obs NOT IN (SELECT id FROM obs)")
            self.db.execute("DELETE FROM uset WHERE id NOT IN (SELECT own FROM obs UNION SELECT shared FROM obs UNION SELECT own FROM ran)")
            self.db.execute("DELETE FROM aux WHERE id NOT IN (SELECT aux FROM obs)")
            self.db.execute("DELETE FROM run WHERE id NOT IN (SELECT run FROM obs) AND started < ?", (limit,))
            self.db.execute("DELETE FROM outside WHERE run NOT IN (SELECT id FROM run)")
            for (i,) in self.db.execute("SELECT id FROM brun WHERE started < ?", (limit,)).fetchall():
                self._drop_brun(i)
            self.db.execute("DELETE FROM bset WHERE id NOT IN (SELECT ev FROM brk UNION SELECT det FROM brk UNION SELECT conf FROM brk UNION SELECT bad FROM brk)")
            named = {t for b, in self.db.execute("SELECT b FROM bset") for t in unpack(b)} | {t for t, in self.db.execute("SELECT test FROM baside")}
            self.db.executemany("DELETE FROM btest WHERE id=?", [(t,) for t, in self.db.execute("SELECT id FROM btest").fetchall() if t not in named])
            used = set()
            for (b,) in self.db.execute("SELECT b FROM uset UNION ALL SELECT b FROM outside"):
                used.update(unpack(b))
            gone = [(u,) for (u,) in self.db.execute("SELECT id FROM unit") if u not in used]
            self.db.executemany("DELETE FROM unit WHERE id=?", gone)
        self.db.execute("VACUUM")

    def stats(self):
        c = lambda t: self.db.execute("SELECT count(*) FROM %s" % t).fetchone()[0]       # noqa: E731
        return {"path": self.path, "bytes": os.path.getsize(self.path), "tests": c("test"), "observations": c("obs"),
                "units": c("unit"), "sets": c("uset"), "runs": c("run"), "environments": c("env")}

    def set(self, i):
        return unpack(self.db.execute("SELECT b FROM uset WHERE id=?", (i,)).fetchone()[0])


def _lines(path):
    op = gzip.open if path.endswith(".gz") else open
    try:
        with op(path, "rt", encoding="utf-8") as fh:
            for ln in fh:
                try:
                    yield json.loads(ln)
                except ValueError:
                    yield None
    except (EOFError, OSError, UnicodeDecodeError):
        yield None


def signature(sha, key):
    return hmac.new(key.encode(), ("dyetb-record:" + sha).encode(), "sha256").hexdigest()


def _signed(path, sha, key):
    try:
        with open((path[:-3] if path.endswith(".gz") else path) + ".sig") as fh:
            return hmac.compare_digest(fh.read().strip(), signature(sha, key))
    except OSError:
        return False
