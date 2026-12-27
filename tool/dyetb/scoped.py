"""`dyetb check --tests FILE...`: the changed lines against only the test files named, the tests written for the change.

No coverage map, no screening and no wider check of other tests: one run of the named files on unchanged code (with
coverage, to see which of them run which changed line), then the breaks. So a survivor says something about these tests
only, "the tests for this change do not notice", never that no test does. With an index of recorded runs, each
such line also says whether other tests are recorded as running its function; the index knows functions, not lines."""
import hashlib
import os
import time

from . import FOOTER, covmap, engine, marks
from .check import DECLARATIONS, _inside_function, _merge_nested, _ranges, n_, per_break_timeout

LABEL = "the tests for this change do not notice"


def name_files(root, given):
    """(test files relative to root, None) or (None, why not)."""
    out = []
    for f in given:
        a = next((p for p in (os.path.join(root, f), os.path.abspath(f)) if os.path.isfile(p)), None)
        if a is None:
            return None, "no such test file: %s" % f
        rel = os.path.relpath(os.path.realpath(a), os.path.realpath(root)).replace(os.sep, "/")
        if rel.startswith("../"):
            return None, "the test file must be inside %s: %s" % (root, f)
        if rel not in out:
            out.append(rel)
    return out, None


def others(ev, rel, line, named, root):
    """What the index says about tests outside the named files and the function of this line; None without an index.
    count, tests: those that ran it themselves (count None: an index merged by an older dyetb does not say). may: those that
    may also depend on it, through shared state it can have filled."""
    if ev is None or ev.ix is None:
        return None
    unit = ev.unit(rel, line)
    ids = ev._ids(rel, {unit})
    if not ids:
        return {"function": unit, "known": False, "file_known": bool(ev._ids(rel)), "count": 0, "may": 0, "tests": []}
    now = ev.file_units(rel).units.get(unit)
    same = {i for i, h in ev.ix.db.execute("SELECT id, h FROM unit") if i in ids and h == now}
    there, ts, ran = {}, [], ev.ran(ids)
    for t, (own, _) in ev._holding(ids).items():
        f = t.split("::", 1)[0]
        if f not in there:
            there[f] = f not in named and os.path.exists(os.path.join(root, f))
        if own and there[f]:
            ts.append(t)
    return {"function": unit, "known": True, "same_version": bool(same), "count": None if ran is None else sum(t in ran for t in ts),
            "may": len(ts) if ran is None else sum(t not in ran for t in ts), "tests": sorted(t for t in ts if ran is None or t in ran)[:5]}


def others_text(o):
    if o is None:
        return None
    if not o["known"]:
        if not o["file_known"]:
            return "Other tests: unknown. The index has nothing about this file: it is new, or the recorded run used another copy of the code."
        return "Other tests: the index has no record of `%s` (new, renamed, or run by no recorded test)." % o["function"]
    f = "`%s`%s" % (o["function"], "" if o["same_version"] else " (an earlier version of it)")
    may = "%s may depend on it through shared state" % n_(o["may"], "other test")
    if o["count"] is None:      # merged by an older dyetb
        return "Other tests: up to %d may run %s; this index does not say which do." % (o["may"], f)
    if not o["count"]:
        return "Other tests: the index records no other test that runs %s%s." % (f, "; " + may if o["may"] else "")
    return "Other tests: %d run %s, for example %s%s. The index records functions, not lines or checks: look there before writing a duplicate." % (
        o["count"], f, ", ".join(o["tests"][:2]), "; " + may if o["may"] else "")


def run(ws, root, named, changes, models, ev, report, pg, deadline, t_start, use_fork, stop_first):
    """Judge the changed lines. Fills report (files, breaks, findings); returns (exit code, why nothing was judged or None)."""
    tm = report["timing"]
    pg.phase("running the named tests", "%d files" % len(named))
    t = time.perf_counter()
    data = os.path.join(ws.tmp, "scoped.data")
    r = ws.run_pytest(files=named, timeout=max(1.0, deadline - t), cov_data=data, cov_include=[ws.path(p) for p in changes], per_test=True)
    tm["clean_run_s"] = round(time.perf_counter() - t, 2)
    report["breaks"], report["findings"] = [], []
    if r.timed_out:
        return 3, "the budget ran out while the named tests ran on unchanged code"
    if r.crashed or r.collect_failed or not r.tests:
        why = "; ".join("%s: %s" % kv for kv in sorted(r.collect_failed.items())) or r.stderr_tail[-400:]
        return 2, "the named tests could not run on unchanged code%s" % (": " + why if why else "")
    lines, imp, _ = covmap.read_lines(ws, data, list(changes), shared=r.shared)
    cmap = covmap.CovMap(clean=r.tests, lines=lines, import_only=imp, measured_files={}, wall=r.wall,
                         startup=max(0.0, r.wall - sum(v.get("duration", 0.0) for v in r.tests.values())))
    aside = {n: "on unchanged code: %s" % v["outcome"] for n, v in r.tests.items() if v["outcome"] in ("failed", "error", "timed out")}
    report["set_aside"] = aside
    everyone = sorted(cmap.passing(r.tests), key=lambda n: (r.tests[n].get("duration", 0.0), n))
    report["scope"] = {"test_files": named, "tests": len(r.tests), "passed": len(everyone)}

    files, todo = {}, []
    for rel, lns in changes.items():
        m, fr, seen = models[rel], {"executable": 0, "reached": [], "unreached": [], "import_only": [], "nothing_to_break": [], "filtered": {},
                                    "not_tried_budget": []}, set()
        # a line of a function that these files only run while they are imported: any of their tests may see it
        covered = cmap.covered_lines(rel) | imp.get(rel, set())
        for ln in lns:
            node = m.stmt_at(ln)
            if node is None or isinstance(node, DECLARATIONS):
                continue
            fr["executable"] += 1
            sl, first = node.lineno, id(node) not in seen
            seen.add(id(node))
            why = m.arid_reason(node)
            if why:
                fr["filtered"][ln] = why
            elif sl not in cmap.lines.get(rel, {}) and not _inside_function(m, node):
                fr["import_only"] += [sl] if first else []
            else:
                b, why = m.break_for_line(ln, covered)
                if sl not in covered:
                    if m.break_for_line(ln, None)[0] is not None and first:
                        fr["unreached"].append(sl)
                    elif first:
                        fr["nothing_to_break"].append(sl)
                elif b is None:
                    if why.startswith("filtered:"):
                        fr["filtered"][ln] = why.split(":", 1)[1]
                    else:
                        fr["nothing_to_break"].append(ln)
                else:
                    ts = cmap.tests_for(rel, sl)
                    todo.append((b, [n for n in everyone if n in ts]))
                    fr["reached"].append(ln)
        files[rel] = fr
    report["files"] = files
    todo.sort(key=lambda x: hashlib.sha256(x[0].id.encode()).hexdigest())     # a budget that ends early leaves out no particular place

    report["fork_server"] = ws.start_server(r.modules) if use_fork and todo else {"used": False}
    tm["setup_s"] = round(time.perf_counter() - t_start, 2)
    pg.phase("breaking", "%d breaks" % len(todo))
    t, limit = time.perf_counter(), lambda ts: per_break_timeout(ts, cmap)

    def judge(b, tests, prior=()):
        """The tests that run the line, then (one cached value is enough to hide a line from coverage) the other named ones."""
        text, x = models[b.file].apply(b), None
        for part in (tests, [n for n in everyone if n not in set(tests)]):
            if part and (x is None or x["status"] in ("survived", "only set-aside tests")):
                y = engine.run_break(ws, b.file, text, part, aside, limit, stop_first=stop_first, deadline=deadline, prior=prior)
                if x is not None and y["status"] in ("survived", "only set-aside tests"):
                    y = dict(x if y["status"] != "survived" else y, results={**x["results"], **y["results"]}, tests_run=x["tests_run"] + y["tests_run"])
                x = y
        return dict(b.to_dict(), description=b.describe(), **(x or {"status": "only set-aside tests", "caught_by": [], "results": {}, "tests_run": 0}))

    judged = ("caught", "survived", "unstable")
    done = []
    for b, tests in todo:
        x = judge(b, tests)
        if x["status"] == engine.NOT_TRIED:
            files[b.file]["not_tried_budget"].append(b.line)
            continue
        if x["status"] in judged and "first_verdict_s" not in tm:
            tm["first_verdict_s"] = round(time.perf_counter() - t_start, 2)
        done.append((b, tests, x))
    for i, (b, tests, x) in enumerate(done):       # caught earlier by a test that later proved unreliable
        if x["status"] == "caught" and any(k in aside for k in x["caught_by"]):
            done[i] = (b, tests, judge(b, tests, [k for k in x["caught_by"] if k in aside]))
    tm["breaks_s"] = round(time.perf_counter() - t, 2)
    breaks = report["breaks"] = [x for _, _, x in done if x["status"] != engine.NOT_TRIED]
    for _, _, x in done:
        if x["status"] == engine.NOT_TRIED:
            files[x["file"]]["not_tried_budget"].append(x["line"])
    report["pytest_runs"], report["test_runs"] = len(ws.counts), sum(ws.counts)

    found = [x for x in breaks if x["status"] in ("survived", "unstable")]
    _merge_nested(found, models)
    marked = marks.not_useful_ids(root)
    report["marked_hidden"] = [x["id"] for x in found if x["id"] in marked]
    found = sorted((x for x in found if not x.get("same_effect_as") and x["id"] not in marked), key=lambda x: (x["file"], x["line"]))
    for x in found:
        x["scoped"], x["label"] = True, LABEL if x["status"] == "survived" else "the tests for this change notice only in some runs"
        x["other_tests"] = others(ev, x["file"], x["line"], set(named), root)
        ran = [n.split("::", 1)[0] for n, o in x["results"].items() if o == "passed"]
        x["test_file"] = max(named, key=lambda f: (ran.count(f), -named.index(f)))
    report["findings"] = found
    report["not_run"] = [{"file": rel, "line": ln, "other_tests": others(ev, rel, ln, set(named), root)}
                         for rel, fr in files.items() for ln in fr["unreached"]]
    left = sum(len(fr["not_tried_budget"]) for fr in files.values())
    report["budget_ran_out"] = bool(left)
    report["not_judged_unreliable"] = [{k: x.get(k) for k in ("id", "file", "line", "func", "description", "unreliable_tests")}
                                       for x in breaks if x["status"] not in judged]
    if not any(x["status"] in judged for x in breaks):
        return (3, "the budget ran out before the first break") if left else (4, "every break had a named test that proved unreliable" if breaks
                                                                              else "the named tests run no changed line that can be broken")
    return 1 if found else 3 if left else 4 if report["not_judged_unreliable"] else 0, None


def show(report, why, code, out):
    p = lambda *a: print(*a, file=out)
    sc, tm = report.get("scope"), report["timing"]
    p("dyetb check --tests: %s only (base: %s)" % (", ".join(report["test_files"]), report["base_how"]))
    if why:
        p("  Nothing was judged: %s." % why.rstrip(".") if code != 2 else "dyetb could not run: %s" % why)
        p("  This is not a pass (exit %d)." % code)
    if sc:
        br = report["breaks"]
        n = lambda s: sum(1 for x in br if x["status"] == s)
        p("  %s ran in %.1f s; %s tried, %d noticed, %d not noticed%s" % (
            n_(sc["tests"], "test"), tm["clean_run_s"], n_(len(br), "break"), n("caught"), n("survived"),
            ", %d noticed in some runs only" % n("unstable") if n("unstable") else ""))
        p("  No other test was run: this says nothing about the rest of the suite.")
    p("  Time: %.1f s%s" % (tm["total_s"], ", first verdict after %.1f s" % tm["first_verdict_s"] if "first_verdict_s" in tm else ""))
    if report.get("findings"):
        p("\nThe tests for this change do not notice:")
    for x in report.get("findings") or ():
        p("  %s:%d%s" % (x["file"], x["line"], "  in %s()" % x["func"] if x.get("func") else ""))
        p("      %s%s" % (x["description"], "" if x["status"] == "survived" else "  (noticed in some runs only)"))
        o = others_text(x["other_tests"])
        if o:
            p("      " + o)
        p("      id %s   (if this is not worth a test: dyetb mark %s not-useful)" % (x["id"], x["id"]))
    if report.get("not_run"):
        p("\nChanged lines the tests for this change do not run (code run in a child process is not seen):")
        by = {}
        for x in report["not_run"]:
            by.setdefault((x["file"], others_text(x["other_tests"])), []).append(x["line"])
        for (f, o), ls in by.items():
            p("  %s: %s %s" % (f, "line" if len(ls) == 1 else "lines", _ranges(ls)))
            if o:
                p("      " + o)
    for key, what in (("not_tried_budget", "Not tried, the budget ran out first (give more with --budget)"),
                      ("import_only", "Run when the module is imported, not broken"), ("nothing_to_break", "Nothing dyetb can break")):
        got = [(f, fr[key]) for f, fr in (report.get("files") or {}).items() if fr.get(key)]
        if got:
            p("\n%s:" % what)
            for f, ls in got:
                p("  %s: %s" % (f, _ranges(set(ls))))
    if report.get("not_judged_unreliable"):
        p("\nNot judged, a named test that runs the line is unreliable:")
        for x in report["not_judged_unreliable"]:
            p("  %s:%d  %s" % (x["file"], x["line"], x["description"]))
    if report.get("set_aside"):
        p("\nNamed tests that do not pass reliably on unchanged code (they judge nothing):")
        for t, w in sorted(report["set_aside"].items()):
            p("  %s  (%s)" % (t, w))
    p("\n" + FOOTER)
