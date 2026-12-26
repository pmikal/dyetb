"""dyetb record, merge, select, reuse, measure, report. The JSON is the contract (docs/contract/)."""
import glob
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

from . import CONTRACT
from .index import Index, IndexError_, _lines, signature
from .inputs import Tree, git

INDEX = os.path.join(".dyetb", "index.sqlite")
RECORDS = os.path.join(".dyetb", "records")
FAILED = ("failed", "error", "timed out")


def add_parsers(sub):
    def common(p):
        p.add_argument("--path", default=".", help="repository root")
        p.add_argument("--json", dest="json_path", nargs="?", const="-", help="write the JSON here (no value: standard output)")
        p.set_defaults(handler=run)
    r = sub.add_parser("record", help="run a test command and record what each test depended on: dyetb record -- pytest ...")
    r.add_argument("--out", help="folder for the record files (default .dyetb/records/<run id>)")
    r.add_argument("--run-id", help="names this run (default: from CI variables, else time and process)")
    r.add_argument("--shard", help="label of this shard, e.g. 3/20")
    r.add_argument("--gzip", action="store_true", help="compress the record files when the run is over")
    r.add_argument("--plan", help="apply a plan of select or reuse: its `skip` tests are left out")
    r.add_argument("--plan-order", action="store_true", help="with --plan: also run in the plan's order")
    r.add_argument("--no-record", action="store_true", help="only run the command (with --plan)")
    common(r)
    r.add_argument("command", nargs="*", help="the test command, after --")
    m = sub.add_parser("merge", help="add record files to the index (repeatable, in any order)")
    m.add_argument("records", nargs="+", help="record files, or folders holding them")
    m.add_argument("--index", help="default .dyetb/index.sqlite")
    m.add_argument("--max-age-days", type=float, help="also drop observations older than this and compact the file")
    common(m)
    for name, text in (("select", "which tests must run for a change, and in what order"),
                       ("reuse", "which earlier passing results still stand for a tree (stricter than select)")):
        s = sub.add_parser(name, help=text)
        s.add_argument("--base", help="only names likely candidates and orders the run; safety never rests on it")
        s.add_argument("--head", help="revision asked about (default: the working tree)")
        s.add_argument("--index", help="default .dyetb/index.sqlite")
        s.add_argument("--model", choices=["names", "module"], default="module" if name == "reuse" else "names")
        s.add_argument("--env", default="latest" if name == "select" else "current",
                       help="environment: latest (newest in the index), current (this interpreter and its packages) or an id")
        s.add_argument("--group", choices=["test", "file"], default="test" if name == "select" else "file",
                       help="file: a test is skipped only when every recorded test of its file is")
        if name == "reuse":
            s.add_argument("--accept-unsigned", action="store_true", help="for an index only this machine writes")
        common(s)
    q = sub.add_parser("measure", help="index size, recording cost, and what a plan would have saved and missed")
    q.add_argument("--index", help="default .dyetb/index.sqlite")
    q.add_argument("--plan", help="a plan made before a full run")
    q.add_argument("--records", nargs="*", help="the record files of that full run")
    common(q)
    from . import effect
    effect.add_parser(sub, index_path)


def run(a):
    try:
        return {"record": record, "merge": merge, "select": plan, "reuse": plan, "measure": measure}[a.cmd](a)
    except (IndexError_, ValueError) as e:
        if a.cmd in ("select", "reuse"):
            return _emit(a, _all(a, "no-usable-index", str(e)), 3)
        print("dyetb could not run: %s" % e, file=sys.stderr)
        return 2


def _emit(a, d, code=0, text=None):
    d = {"contract": CONTRACT, "command": a.cmd, **d}
    if a.json_path == "-":
        print(json.dumps(d, indent=1, sort_keys=True))
        return code
    if a.json_path:
        os.makedirs(os.path.dirname(os.path.abspath(a.json_path)), exist_ok=True)
        with open(a.json_path, "w") as fh:
            json.dump(d, fh, indent=1, sort_keys=True)
    print(text or json.dumps(d.get("counts") or d.get("fallback") or {}, sort_keys=True))
    return code


# ---- record ---------------------------------------------------------------------------------------
def revision(root):
    rev = git(root, "rev-parse", "HEAD")
    if not rev:
        return {"rev": None, "tree": None, "dirty": True}
    st = git(root, "status", "--porcelain", "--untracked-files=normal") or ""
    dirty = any(not ln[3:].startswith(".dyetb") for ln in st.splitlines())
    return {"rev": rev, "tree": git(root, "rev-parse", "HEAD^{tree}"), "dirty": dirty}


def extra(root, rev):
    """Files here and not in the revision, and the reverse; None when there are too many to carry."""
    if not rev["rev"]:
        return None
    old = {p for p in (git(root, "ls-tree", "-r", "-z", "--name-only", rev["rev"]) or "").split("\0") if p}
    now = set(Tree(root).blobs)
    d = {"added": sorted(now - old), "gone": sorted(old - now)}
    return d if len(d["added"]) + len(d["gone"]) <= 2000 else None


def record(a):
    if not a.command:
        print("dyetb could not run: give the test command after --, e.g. dyetb record -- pytest -q", file=sys.stderr)
        return 2
    root = os.path.abspath(a.path)
    e = os.environ
    rid = a.run_id or ("gh-%s-%s" % (e["GITHUB_RUN_ID"], e.get("GITHUB_RUN_ATTEMPT", "1")) if e.get("GITHUB_RUN_ID")
                       else time.strftime("%Y%m%dT%H%M%S") + "-%d" % os.getpid())
    out = os.path.abspath(a.out or os.path.join(root, RECORDS, rid))
    env = dict(e)
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    plugins = [p for p in env.get("PYTEST_PLUGINS", "").split(",") if p]
    if not a.no_record:
        here = revision(root)
        meta = {"run_id": rid, "shard": a.shard, "ref": e.get("GITHUB_REF"), "event": e.get("GITHUB_EVENT_NAME"),
                **here, "extra": extra(root, here) if here["dirty"] else None, "globals": Tree(root).globals()}
        env.update({"DYETB_RECORD_OUT": out, "DYETB_RECORD_META": json.dumps(meta), "DYETB_RECORD_RUN": rid.replace("/", "_")
                    + ("-s" + a.shard.replace("/", "of") if a.shard else "")})
        env.pop("DYETB_RECORD_OWNER", None)
        plugins.append("dyetb.ti.recorder")
    env["DYETB_RECORD_ROOT"] = root
    if a.plan:
        env["DYETB_PLAN"] = os.path.abspath(a.plan)
        if a.plan_order:
            env["DYETB_PLAN_ORDER"] = "1"
        plugins.append("dyetb.ti.apply")
        tree = revision(root)
        if tree["tree"] and not tree["dirty"]:
            env["DYETB_PLAN_TREE"] = tree["tree"]
    env["PYTEST_PLUGINS"] = ",".join(plugins)
    if subprocess.run([sys.executable, "-c", "import dyetb"], env={k: v for k, v in e.items()}, cwd=root,
                      capture_output=True).returncode:
        env["PYTHONPATH"] = os.pathsep.join([here] + [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p])
    try:
        rc = subprocess.run(a.command, env=env, cwd=root).returncode
    except OSError as x:
        print("dyetb could not run: %s" % x, file=sys.stderr)
        return 127
    if not a.no_record:
        files = sorted(glob.glob(os.path.join(out, "*.jsonl")) + glob.glob(os.path.join(out, "*.jsonl.part")))
        key = e.get("DYETB_KEY")
        for f in files:
            if key and not f.endswith(".part"):
                with open(f, "rb") as fh:
                    sha = hashlib.sha256(fh.read()).hexdigest()
                with open(f + ".sig", "w") as fh:
                    fh.write(signature(sha, key))
            if a.gzip and not f.endswith(".part"):
                with open(f, "rb") as src, gzip.open(f + ".gz", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.unlink(f)
        files = [f + ".gz" if a.gzip and not f.endswith(".part") else f for f in files]
        if a.json_path:
            _emit(a, {"run_id": rid, "out": out, "files": [os.path.basename(f) for f in files], "exit": rc}, 0, " ")
        elif not files:
            print("dyetb record: nothing was recorded (did the command start pytest?)", file=sys.stderr)
    return rc       # always the test command's own exit code


# ---- merge ----------------------------------------------------------------------------------------
def find_records(args):
    out = []
    for r in args:
        if os.path.isdir(r):
            for ext in ("*.jsonl", "*.jsonl.gz", "*.jsonl.part"):
                out += glob.glob(os.path.join(r, "**", ext), recursive=True)
        else:
            out.append(r)
    return sorted(set(out))


def index_path(a):
    return a.index or os.path.join(os.path.abspath(a.path), INDEX)


def merge(a):
    t0 = time.perf_counter()
    ix = Index(index_path(a), create=True)
    files = find_records(a.records)
    res = []
    for f in files:
        try:
            res.append(ix.merge_file(f, os.environ.get("DYETB_KEY")))
        except (KeyError, TypeError, AttributeError, OSError) as x:     # its transaction was rolled back
            res.append({"file": f, "status": "unreadable", "tests": 0, "error": "%s: %s" % (type(x).__name__, x)})
    if a.max_age_days:
        ix.compact(a.max_age_days)
    n = lambda s: sum(1 for r in res if r["status"].startswith(s))       # noqa: E731
    counts = {"files": len(files), "merged": n("merged"), "incomplete": n("merged, incomplete"), "duplicate": n("duplicate"),
              "unreadable": n("unreadable") + n("unsupported"), "tests": sum(r["tests"] for r in res),
              "seconds": round(time.perf_counter() - t0, 2)}
    return _emit(a, {"counts": counts, "files": res, "index": ix.stats()}, 0 if files else 2)


# ---- select, reuse --------------------------------------------------------------------------------
def _all(a, code, detail):
    return {"head": {"rev": a.head}, "model": a.model, "fallback": {"code": code, "detail": detail}, "skip": [],
            "run": {"everything_not_in_skip": True, "tests": []}, "counts": {"skip": 0, "run": None}}


def plan(a):
    from . import impact
    t0 = time.perf_counter()
    root = os.path.abspath(a.path)
    impact.ALLOW_UNSIGNED[0] = getattr(a, "accept_unsigned", False)
    ix = Index(index_path(a))
    imp = impact.Impact(ix, root, a.head, a.model, a.env)
    got = {n: v for n, v in impact.judge_all(imp, a.cmd).items() if v["verdict"] != "removed"}
    if not got:
        return _emit(a, _all(a, "empty-index", "no observation in the index"), 3)
    if a.group == "file":
        broken = {n.split("::", 1)[0] for n, v in got.items() if v["verdict"] != "unaffected"}
        for n, v in got.items():
            if v["verdict"] == "unaffected" and n.split("::", 1)[0] in broken:
                got[n] = dict(v, verdict="unknown", code="file-not-whole", reasons=[{"change": "another test of its file must run"}])
    stat = {n: (r, f, fl, d, lf) for n, r, f, fl, d, lf in ix.db.execute("SELECT n, runs, fails, flips, dur, last_fail FROM test")}
    cand = _candidates(imp, root, a.base) if a.base else {}
    todo = []
    for n, v in got.items():
        if v["verdict"] == "unaffected":
            continue
        r, f, fl, d, lf = stat[n]
        todo.append({"id": n, "verdict": v["verdict"], "code": v["code"], "reasons": v["reasons"], "candidate": n in cand,
                     "recorded": v["recorded"], "duration_s": round(d, 3), "failed_before": f})
    todo.sort(key=lambda t: (t["code"] != "last-outcome-failed", not t["candidate"], -cand.get(t["id"], 0), t["verdict"] != "affected",
                             -min(1.0, t["failed_before"] / max(1, stat[t["id"]][0])), t["duration_s"], t["id"]))
    skip = sorted(n for n, v in got.items() if v["verdict"] == "unaffected")
    known = {n.split("::", 1)[0] for n in got}
    from ..gitdiff import is_test_name
    new = sorted(p for p in imp.tree.blobs if is_test_name(p) and os.path.basename(p) != "conftest.py" and p.endswith(".py") and p not in known)
    codes = {}
    for t in todo:
        codes[t["code"]] = codes.get(t["code"], 0) + 1
    hr = revision(root) if a.head is None else {"rev": git(root, "rev-parse", a.head), "tree": git(root, "rev-parse", a.head + "^{tree}"), "dirty": False}
    if hr["dirty"]:
        hr["tree"] = None
    saved = sum(stat[n][3] for n in skip)
    total = sum(stat[n][3] for n in got)
    d = {"base": a.base, "head": hr, "model": a.model, "group": a.group, "environment": a.env, "options": imp.options, "fallback": None, "skip": skip,
         "run": {"everything_not_in_skip": True, "tests": todo, "unrecorded_test_files": new},
         "counts": {"recorded": len(got), "skip": len(skip), "run": len(todo), "candidates": len(cand), "by_code": codes,
                    "skip_seconds": round(saved, 1), "recorded_seconds": round(total, 1), "seconds": round(time.perf_counter() - t0, 2)}}
    if a.cmd == "reuse":
        d["results"] = [{"id": n, "result": "passed", "from": got[n]["recorded"]} for n in skip]
    text = "dyetb %s: %d of %d recorded tests %s (%.0f of %.0f s); %d must run, and every test not recorded%s." % (
        a.cmd, len(skip), len(got), "need not run" if a.cmd == "select" else "have a result that stands", saved, total, len(todo),
        " (%d test files)" % len(new) if new else "")
    return _emit(a, d, 0, text)


def _candidates(imp, root, base):
    """Tests whose own recorded code holds a function (by name, whatever version was recorded) that the change
    touches: positive evidence only. The value ranks them: a changed function that few tests run says more than one
    that all run."""
    old, touched = Tree(root, base), set()
    for p in set(old.blobs) | set(imp.tree.blobs):
        if p.endswith(".py") and old.blobs.get(p) != imp.tree.blobs.get(p):
            a, b = old.units(p), imp.tree.units(p)
            ua, ub = (a.units if a else {}), (b.units if b else {})
            touched |= {(p, n) for n in ua.keys() | ub.keys() if ua.get(n) != ub.get(n)}
    ids = {i for i, (p, n, _, _) in imp.unit.items() if (p, n) in touched}
    memo, hits = {}, {}
    for n, own in imp.db.execute("SELECT t.n, o.own FROM obs o JOIN test t ON t.id=o.test"):
        if own not in memo:
            memo[own] = {imp.unit[i][:2] for i in imp.set(own)[0] & ids}
        if memo[own]:
            hits.setdefault(n, set()).update(memo[own])
    users = {}
    for us in hits.values():
        for u in us:
            users[u] = users.get(u, 0) + 1
    return {n: sum(1 / users[u] for u in us) for n, us in hits.items()}


# ---- measure --------------------------------------------------------------------------------------
def measure(a):
    ix = Index(index_path(a))
    db = ix.db
    runs = db.execute("SELECT count(*), sum(tests), sum(cost), sum(wall), sum(complete), sum(trust='signed') FROM run").fetchone()
    fl = db.execute("SELECT n, runs, fails, flips FROM test WHERE flips>0 ORDER BY flips DESC, n LIMIT 50").fetchall()
    d = {"index": ix.stats(),
         "recording": {"runs": runs[0], "tests": runs[1], "complete_runs": runs[4], "signed_runs": runs[5],
                       "recorder_seconds": round(runs[2] or 0, 1), "process_seconds": round(runs[3] or 0, 1),
                       "recorder_share": round((runs[2] or 0) / runs[3], 4) if runs[3] else None,
                       "note": "time inside the recorder's own hooks; event callbacks are not in it. Compare a run with and "
                               "without `dyetb record` for the whole overhead"},
         "unreliable_tests": [{"id": n, "runs": r, "failures": f, "different_outcomes_on_same_code": x} for n, r, f, x in fl]}
    if a.plan:
        with open(a.plan) as fh:
            p = json.load(fh)
        seen = {}
        for f in find_records(a.records or []):
            for ln in _lines(f):
                if ln and ln.get("k") == "test":
                    seen[ln["n"]] = ln
        skip = set(p["skip"])
        failed = {n for n, t in seen.items() if t["o"] in FAILED}
        flips = {n for n, x in db.execute("SELECT n, flips FROM test") if x}
        missed = sorted(failed & skip)
        secs = lambda ns: round(sum(seen[n]["t"] for n in ns if n in seen), 1)        # noqa: E731
        d["plan"] = {"command": p.get("command"), "model": p.get("model"), "fallback": p.get("fallback"), "full_run_tests": len(seen),
                     "full_run_seconds": secs(seen), "skipped": len(skip & seen.keys()), "skipped_seconds": secs(skip),
                     "failures": len(failed), "failures_the_plan_runs": len(failed - skip),
                     "missed_failures": [{"id": n, "known_unreliable": n in flips or bool(seen[n].get("r"))} for n in missed],
                     "missed_deterministic_failures": sum(1 for n in missed if n not in flips and not seen[n].get("r"))}
    return _emit(a, d, 0, json.dumps({k: d[k] for k in ("index", "plan") if k in d}, indent=1))
