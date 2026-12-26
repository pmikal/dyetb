"""`dyetb verify`: does a new test catch a finding's break?

The test file is run twice on the current code, then twice with the finding's break applied, in a
private copy of the repo (the working tree is never touched). "Verified" (exit 0) only if every
test in the file passes on both clean runs, and the same test fails during the call phase
on both mutated runs. Infrastructure errors, skips and timeouts cannot verify a repair.
Same configuration and test roots as `dyetb check`. Hard budget (default 2 min) for each task.

Exit: 0 verified; 1 not verified (says which half failed); 2 could not run; 3 the budget ran out
first. `--all`: tasks whose finding is marked not useful (`dyetb mark ID not-useful`) are counted
on their own and not run. 0 if every task with a test verified and at least one task verified or
is marked, 1 if any did not verify, 4 if no task has a test yet and none is marked, 2 or 3 as above.
"""
import json
import os
import sys
import time

from . import FOOTER, __version__, marks, tasks as T
from .check import package_root
from .engine import CAUGHT
from .workspace import Workspace, keep_note, note_crash

VERIFIED, NOT_VERIFIED, COULD_NOT, BUDGET, NO_TEST = 0, 1, 2, 3, 4
RUNS = 2


class _Budget(Exception):
    pass


def _fails(r):
    """(failed, why) for one run of the test file."""
    bad = sorted(t for t, v in r.tests.items() if v.get("outcome") in CAUGHT)
    if r.collect_failed:
        return True, "could not be collected: %s" % "; ".join("%s: %s" % kv for kv in sorted(r.collect_failed.items()))
    if r.crashed:
        return True, "pytest did not finish"
    if r.timed_out:
        return True, "went past its time limit"
    if bad:
        return True, "failed: %s" % ", ".join(bad[:5]) + (" and %d more" % (len(bad) - 5) if len(bad) > 5 else "")
    return False, "%d test%s passed" % (len(r.tests), "" if len(r.tests) == 1 else "s")


def _one(ws, task, test, deadline, out):
    """Verify one task with an open workspace. Returns (code, record)."""
    rec = {"id": task["id"], "file": task["file"], "line": task["line"], "test": test, "runs": []}
    rel = task["file"]
    try:
        with open(ws.path(rel), "rb") as fh:
            raw = fh.read()
    except OSError:
        return COULD_NOT, dict(rec, verdict="could not run", why="%s is not in the repo" % rel)
    if T.sha(raw) != task["file_sha256"]:
        return COULD_NOT, dict(rec, verdict="could not run",
                               why="%s has changed since the task was written, so the break might not land on the same code. "
                                   "The goal is a new test only; if the source changed on purpose, run dyetb check --tasks again." % rel)
    try:
        broken = T.apply(raw, task)
    except ValueError as e:
        return COULD_NOT, dict(rec, verdict="could not run", why=str(e))
    if not os.path.exists(ws.path(test)):
        return NO_TEST, dict(rec, verdict="no test yet", why="%s does not exist" % test)
    if ws.roots is not None and ws.config.root_of(test) is None:
        return COULD_NOT, dict(rec, verdict="could not run", why="%s is under none of the test roots in %s" % (test, ws.config.where))

    def run(label):
        left = deadline - time.perf_counter()
        if left <= 0.5:
            raise _Budget(label)
        clean = max((x["wall_s"] for x in rec["runs"] if x["code"] == "current"), default=None)
        own = None if clean is None else max(5.0, 10.0 * clean)
        to = left if own is None else min(own, left)
        r = ws.run_pytest(files=[test], timeout=to, fresh=True)
        if r.timed_out and (own is None or to < own):     # cut by the budget, not by its own limit: no verdict
            raise _Budget(label)
        failed, why = _fails(r)
        if not r.tests and not failed:
            failed, why = None, "no test was collected from %s" % test
        rec["runs"].append({"code": label, "failed": failed, "why": why, "wall_s": round(r.wall, 2),
                            "tests": {t: v.get("outcome") for t, v in sorted(r.tests.items())},
                            "output_tail": r.stderr_tail[-1500:] if failed else ""})
        return failed, why, r

    clean_nodes = None
    catches = None
    try:
        for i in range(RUNS):
            failed, why, r = run("current")
            if failed is None:
                return NOT_VERIFIED, dict(rec, verdict="not verified", half="current code", why=why)
            if failed:
                return NOT_VERIFIED, dict(rec, verdict="not verified", half="current code",
                                          why="on the current code the test %s (run %d of %d); it must pass there" % (why, i + 1, RUNS),
                                          output_tail=r.stderr_tail[-1500:])
            if (r.returncode != 0 or r.missing or any(t.get("outcome") != "passed" for t in r.tests.values())
                    or (clean_nodes is not None and set(r.tests) != clean_nodes)):
                return NOT_VERIFIED, dict(rec, verdict="not verified", half="current code",
                                          why="the same tests must all pass in both clean runs")
            clean_nodes = set(r.tests)
        with ws.swap(rel, broken):
            for i in range(RUNS):
                failed, why, r = run("break")
                if not failed:
                    return NOT_VERIFIED, dict(rec, verdict="not verified", half="break",
                                              why="with the break applied the test still passed (run %d of %d: %s); "
                                                  "it does not notice this break" % (i + 1, RUNS, why))
                failed_nodes = {t for t, v in r.tests.items() if v.get("outcome") == "failed"}
                if (r.returncode != 1 or r.crashed or r.timed_out or r.collect_failed or r.missing
                        or set(r.tests) != clean_nodes
                        or any(v.get("outcome") not in ("passed", "failed") for v in r.tests.values())):
                    return NOT_VERIFIED, dict(rec, verdict="not verified", half="break",
                                              why="the mutated run did not finish normally with the same tests")
                catches = failed_nodes if catches is None else catches & failed_nodes
                if not catches:
                    return NOT_VERIFIED, dict(rec, verdict="not verified", half="break",
                                              why="no single test consistently failed with the break")
            rec["caught_by"] = sorted(catches)
    except _Budget as e:
        return BUDGET, dict(rec, verdict="budget ran out", why="the budget ran out during a run on the %s"
                            % ("current code" if str(e) == "current" else "break"))
    return VERIFIED, dict(rec, verdict="verified", why="passed on the current code and failed with the break, %d times each" % RUNS)


def _class(rec):
    """The result class (indexed.py) of one verified task."""
    v = rec["verdict"]
    if v == "verified":
        return "detected_by_proposed"
    if v == "budget ran out":
        return "inconclusive"
    if v == "not verified":     # it ran with the break and passed, or it is not a usable test
        return "survived_subset" if rec["half"] == "break" and any(x["code"] == "break" and not x["failed"] for x in rec["runs"]) else "flaky_or_invalid"
    return "inconclusive" if v == "could not run" else None


def _evidence(root, tasks_dir, results):
    """Verified detections, for the next index, when recordings are kept in this repository."""
    recs = os.path.join(root, ".dyetb", "records")
    rows = []
    if os.path.isdir(recs):
        from .ti import breaks as tib
        ev = tib.Evidence(None, root)
        for r in results:
            if r.get("class") == "detected_by_proposed":
                u = ev.unit(r["file"], r["line"])
                rows.append({"id": r["id"], "file": r["file"], "line": r["line"], "unit": u, "hash": ev.file_units(r["file"]).units.get(u),
                             "operator": T.load(tasks_dir, r["id"])["break"]["operator"], "class": r["class"], "detected": r["caught_by"],
                             "confirmed": r["caught_by"], "passed": sorted(set(r["runs"][-1]["tests"]) - set(r["caught_by"]))})
        if rows:
            tib.write(recs, "verify", root, rows)


def _print_one(rec, out):
    p = lambda *a: print(*a, file=out)
    head = "%s %s (%s:%d) with %s" % (rec["verdict"], rec["id"], rec["file"], rec["line"], rec["test"])
    p(head)
    p("  %s" % rec["why"])
    if rec.get("half"):
        p("  The half that failed: %s." % ("the current code (the test must pass there)" if rec["half"] == "current code"
                                           else "the break (the test must fail with it)"))
    if rec.get("output_tail"):
        p("  Last lines of pytest's output:")
        for ln in rec["output_tail"].strip().splitlines()[-15:]:
            p("    " + ln)


def run_verify(root, fid=None, test=None, tasks_dir=T.DEFAULT_DIR, budget_s=120.0, json_path=None, out=None, all_=False):
    out = out or sys.stdout
    t_start = time.perf_counter()
    root = os.path.abspath(root)
    tasks_dir = tasks_dir if os.path.isabs(tasks_dir) else os.path.join(os.getcwd(), tasks_dir)
    rep = {"schema_version": 1, "tool": "dyetb verify", "version": __version__, "root": root, "tasks_dir": tasks_dir, "budget_s": budget_s,
           "results": []}

    def done(code, msg=None):
        for r in rep["results"]:
            r["class"] = _class(r)
        try:
            _evidence(root, tasks_dir, rep["results"])
        except (OSError, ValueError, KeyError) as e:
            rep["evidence_error"] = str(e)
        rep["timing"] = {"total_s": round(time.perf_counter() - t_start, 3)}
        rep["exit"] = code
        if msg:
            print(msg, file=out)
        if json_path:
            with open(json_path, "w") as fh:
                json.dump(rep, fh, indent=1, sort_keys=True, default=str)
        return code

    if not os.path.isdir(tasks_dir):
        return done(COULD_NOT, "dyetb could not run: no task folder %s (run dyetb check --tasks %s first)" % (tasks_dir, tasks_dir))
    if all_:
        try:
            todo = [T.load(tasks_dir, i) for i in T.all_ids(tasks_dir)]
        except (OSError, ValueError) as e:
            return done(COULD_NOT, "dyetb could not run: %s" % e)
        marked = marks.not_useful_ids(root)
        reason = {m["id"]: m.get("reason", "") for m in marks.load(root)}
        for t in todo:
            if t["id"] in marked:
                f = t["suggested_test_file"]
                rep["results"].append({"id": t["id"], "file": t["file"], "line": t["line"], "test": f,
                                       "verdict": "marked not useful", "reason": reason.get(t["id"], ""),
                                       "test_exists": os.path.exists(os.path.join(root, f))})
        pairs = [(t, t["suggested_test_file"]) for t in todo if t["id"] not in marked]
    else:
        try:
            task = T.load(tasks_dir, fid)
        except (OSError, ValueError) as e:
            return done(COULD_NOT, "dyetb could not run: %s" % e)
        test = os.path.relpath(os.path.abspath(os.path.join(root, test)) if not os.path.isabs(test) else test, root).replace(os.sep, "/")
        if test.startswith("../"):
            return done(COULD_NOT, "dyetb could not run: the test file must be inside %s" % root)
        pairs = [(task, test)]
    have = [(t, f) for t, f in pairs if os.path.exists(os.path.join(root, f))]
    rep["results"] += [{"id": t["id"], "file": t["file"], "line": t["line"], "test": f, "verdict": "no test yet",
                       "why": "%s does not exist" % f} for t, f in pairs if (t, f) not in have]
    if not have:
        if not all_:
            return done(COULD_NOT, "dyetb could not run: no such test file: %s" % pairs[0][1])
        if any(r["verdict"] == "marked not useful" for r in rep["results"]):
            return done(VERIFIED, _summary(rep, out_text=True) + "\n" + FOOTER)
        return done(NO_TEST, _summary(rep, out_text=True) + "\nNo task has a test yet, so nothing was verified (exit %d).\n\n%s"
                    % (NO_TEST, FOOTER))
    ws = None
    code = VERIFIED
    try:
        ws = Workspace(root)             # one private copy; each break is applied and restored in it
        for t, _ in have:
            ws.add_import_root(package_root(ws.root, t["file"]))
        for t, f in have:
            # one budget per task; a single verify counts its copy of the repo too
            deadline = (t_start if not all_ else time.perf_counter()) + budget_s - min(5.0, max(0.5, 0.02 * budget_s))
            c, rec = _one(ws, t, f, deadline, out)
            rep["results"].append(rec)
            if not all_:
                code = c
                _print_one(rec, out)
        if all_:
            v = sum(1 for r in rep["results"] if r["verdict"] in ("verified", "marked not useful"))
            nv = [r for r in rep["results"] if r["verdict"] not in ("verified", "no test yet", "marked not useful")]
            code = NOT_VERIFIED if nv else VERIFIED if v else NO_TEST
            print(_summary(rep, out_text=True), file=out)
            for r in nv:
                _print_one(r, out)
                print("", file=out)
            print(FOOTER, file=out)
        else:
            print("\n" + FOOTER, file=out)
        rep["exit"] = code
        keep_note(ws, code if code in (COULD_NOT, BUDGET) else 0, rep)
        return done(code)
    except Exception as e:
        note_crash(ws, e)
        raise
    finally:
        if ws is not None:
            ws.close()


def _summary(rep, out_text=False):
    rs = rep["results"]
    v = [r for r in rs if r["verdict"] == "verified"]
    nt = [r for r in rs if r["verdict"] == "no test yet"]
    mk = [r for r in rs if r["verdict"] == "marked not useful"]
    nv = [r for r in rs if r not in v and r not in nt and r not in mk]
    rep["summary"] = {"tasks": len(rs), "verified": len(v), "not_verified": len(nv), "no_test_yet": len(nt),
                      "marked_not_useful": len(mk)}
    L = ["dyetb verify --all: %d task%s in %s" % (len(rs), "" if len(rs) == 1 else "s", rep["tasks_dir"]),
         "  verified: %d" % len(v)] + ["    %s %s:%d  %s" % (r["id"], r["file"], r["line"], r["test"]) for r in v] + \
        ["  not verified: %d" % len(nv)] + ["    %s %s:%d  %s  (%s)" % (r["id"], r["file"], r["line"], r["test"], r["verdict"]) for r in nv] + \
        ["  no test yet: %d" % len(nt)] + ["    %s %s:%d  (expected %s)" % (r["id"], r["file"], r["line"], r["test"]) for r in nt] + \
        ["  marked not useful: %d" % len(mk)] + ["    %s %s:%d  %s%s" % (r["id"], r["file"], r["line"], r.get("reason") or "(no reason given)",
                                                                       "  (a test file exists too; not run)" if r.get("test_exists") else "")
                                                for r in mk]
    return "\n".join(L) + "\n"
