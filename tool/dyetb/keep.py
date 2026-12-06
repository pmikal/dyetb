"""`dyetb keep`: keep a new test only if it passes on the real code and catches a break that no
existing test catches (Meta's practice; IMPLEMENTATION_NOTES §2).

Gates, in order (ACH §1, Fig. 1; H&C §2.5):
 1. it is collected                          (ACH assurance 1, "Buildable")
 2. it passes 5 times on the real code      (assurance 2, "Valid regression test": "pass and do
                                             so consistently"; 5 is dyetb's own number, D-035)
 3. it catches at least one break that the existing tests let survive
                                            (assurance 3, "Hardening"; candidate targets are the
                                             survivors of the existing suite, ACH §1)
Reasons for rejection: does not collect; fails on the real code; flaky; catches nothing; only
catches what existing tests already catch; interferes with the existing tests.

Breaks: every break the operators make on the lines the new test runs (not only one per line:
the test may aim at any of them), filtered by the same rules as `check`. Optional model mode
(off by default) adds model-written breaks and lets a model mark survivors as equivalent
(ACH §2, §5); it never makes dyetb accept a test.

What a kept test means (H&C §3.3, weak hardening): it passes now and would notice at least one
plausible change that no existing test notices. dyetb does not check that its assertions are right.
"""
import ast
import hashlib
import json
import os
import random
import sys
import time

from . import FOOTER, __version__
from .check import BUDGET, CAUGHT, DECLARATIONS, NOTHING_JUDGED, _credit_importers, load_config, n_, package_root, per_break_timeout
from .imports import ImportGraph
from .engine import ASIDE_REASON, MAX_ASIDE_ROUNDS
from .covmap import build as build_map
from .filter_rules import Filter
from .gitdiff import is_test_path
from .mutants import FileModel
from .workspace import Workspace, keep_note, note_crash

PASS_RUNS = 5          # D-035
SCREEN_RUNS = 3        # D-037: existing tests that fail or change result are set aside
KEEP_NOTE = ("A kept test passes on the current code and would notice at least one change that no "
             "existing test notices. dyetb did not check that its assertions are right; a person should.")


def _source_files(root):
    out = []
    for dirpath, dirnames, names in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in
                             {"__pycache__", "venv", "node_modules", "build", "dist", "mutants"})
        for n in sorted(names):
            if n.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, n), root)
                if not is_test_path(rel):
                    out.append(rel)
    return out


def run_keep(root, test_path, budget_s=300.0, json_path=None, out=None, max_breaks=400, model=None,
             use_fork=True, runs=PASS_RUNS):
    out = out or sys.stdout
    t0 = time.perf_counter()
    deadline = t0 + budget_s     # D-074 item 4 (defects 10, 17): the budget bounds every step, not only the breaks
    left = lambda: deadline - time.perf_counter()
    root = os.path.abspath(root)
    # the test file may be named from the current folder or from --path (D-074 item 2)
    if not os.path.exists(os.path.abspath(test_path)) and os.path.exists(os.path.join(root, test_path)):
        test_path = os.path.join(root, test_path)
    rel_test = os.path.relpath(os.path.abspath(test_path), root)
    cfg = load_config(root)
    filt = Filter(user_calls=cfg.get("arid_calls", ()), disabled=cfg.get("disable_rules", ()))
    rep = {"tool": "dyetb keep", "version": __version__, "test_file": rel_test, "footer": FOOTER, "note": KEEP_NOTE}
    p = lambda *a: print(*a, file=out)

    ws = None

    def finish(verdict, reason, code, **extra):
        rep.update({"verdict": verdict, "reason": reason, "exit": code, "wall_s": round(time.perf_counter() - t0, 2)}, **extra)
        note = keep_note(ws, code, rep)
        _print(rep, p)
        if note:
            p(note)
        if json_path:
            os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
            with open(json_path, "w") as fh:
                json.dump(rep, fh, indent=1, sort_keys=True, default=str)
        return code

    if not os.path.exists(os.path.join(root, rel_test)):
        return finish("could not run", "no such file: %s" % rel_test, 2)
    sources = _source_files(root)
    ws = Workspace(root)

    def out_of_budget(where):
        rep["setup_unfinished"] = where
        return finish("not judged", "the budget (%.0f s) ran out during %s, before any break was tried, so dyetb "
                      "measured nothing. Give more time with --budget." % (budget_s, where), BUDGET)

    def run(nodeids, to, **kw):
        """A pytest run cut to the time left; raises _Budget if the cut stopped it."""
        cut = left() < to
        r = ws.run_pytest(nodeids=nodeids, timeout=max(0.5, min(to, left())), **kw)
        if cut and r.timed_out:
            raise _Budget()
        return r
    try:
        for rel in sources:
            ws.add_import_root(package_root(ws.root, rel))
        # 1. the new test alone, with coverage of every source file: which lines does it run?
        new_map = build_map(ws, sources, files=[rel_test], timeout=max(0.5, left()))
        if new_map.run.timed_out:
            return out_of_budget("the coverage run of the new test")
        new_tests = sorted(new_map.clean)
        rep["new_tests"] = new_tests
        if not new_tests or new_map.run.crashed:
            return finish("rejected", "does not collect: pytest found no test in the file, or could not import it", 1,
                          detail=new_map.run.stderr_tail[-1500:])
        if new_map.outside_copy:
            return finish("could not run", "the tests import code from outside the working copy: %s" % new_map.outside_copy, 2)
        reached = {rel: sorted(lines) for rel, lines in new_map.lines.items() if lines}
        rep["reached"] = {rel: len(v) for rel, v in reached.items()}

        if use_fork:
            rep["fork_server"] = ws.start_server(new_map.run.modules)

        # 2. passes 5 times on the real code (each run a new process)
        outcomes = {t: [] for t in new_tests}
        for i in range(runs):
            try:
                r = run(new_tests, max(60.0, 10 * new_map.wall))
            except _Budget:
                return out_of_budget("run %d of %d of the new test on the real code" % (i + 1, runs))
            for t in new_tests:
                outcomes[t].append(r.tests.get(t, {}).get("outcome", "not run"))
        rep["runs_on_real_code"] = outcomes
        bad = {t: o for t, o in outcomes.items() if any(x != "passed" for x in o)}
        early = None   # a gate failed: still list the breaks the test could aim at, then reject
        if bad:
            if all(all(x != "passed" for x in o) for o in bad.values()):
                early = dict(reason="fails on the real code", failing=bad,
                             advice=("Either the test is wrong, or it has found a real bug in the current code. "
                                     "dyetb only keeps tests that pass now; a person must decide which it is (H&C §1)."))
            else:
                early = dict(reason="flaky: its result changes between identical runs on the real code", failing=bad)

        # 3. existing tests that run the same lines: map them, screen them for flakiness
        existing_map = build_map(ws, sorted(reached), timeout=max(0.5, left()))
        if existing_map.run.timed_out:
            return out_of_budget("the coverage run of the existing tests (the whole suite)")
        # D-075 item 1 (option A), as in check: tests of the files whose import at collection runs a
        # line that a test runs judge it too
        graph = ImportGraph(ws.root, sorted({"" if os.path.relpath(p, ws.root) == "." else os.path.relpath(p, ws.root).replace(os.sep, "/")
                                             for p in ws.import_roots}))
        line_models = {}
        for rel in reached:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                line_models[rel] = FileModel(rel, fh.read())
        rep["judges_from_imports"] = {}
        _credit_importers(existing_map.lines, line_models, graph, existing_map.clean, rep["judges_from_imports"])
        rep["judges_from_imports"] = sum(len(ts) for per in rep["judges_from_imports"].values() for ts in per.values())
        existing = {t for t in existing_map.clean if t.split("::", 1)[0] != rel_test}
        judges = sorted(t for t in existing if existing_map.clean[t]["outcome"] == "passed"
                        and any(t in existing_map.tests_for(rel, ln) for rel in reached for ln in reached[rel]))
        set_aside = {}
        for i in range(SCREEN_RUNS):
            if not judges:
                break
            try:
                r = run(judges, max(60.0, 10 * existing_map.wall))
            except _Budget:
                return out_of_budget("screening run %d of %d of the existing tests" % (i + 1, SCREEN_RUNS))
            for t in judges:
                o = r.tests.get(t, {}).get("outcome", "not run")
                if o != "passed" and t not in set_aside:
                    set_aside[t] = "run %d of %d on unchanged code: %s" % (i + 1, SCREEN_RUNS, o)
        rep["set_aside"] = set_aside

        # interference: the new test together with the tests that run the same code
        together = sorted(set(judges) - set(set_aside)) + new_tests
        if early is None:
            try:
                r = run(together, max(60.0, 10 * (existing_map.wall + new_map.wall)))
            except _Budget:
                return out_of_budget("the run of the new test together with the existing tests")
            hurt = sorted(t for t in together if r.tests.get(t, {}).get("outcome") != "passed")
            if hurt:
                early = dict(reason="interferes: run together with the existing tests, these fail", failing=hurt)

        # 4. breaks on the lines the new test runs
        models, breaks, filtered = {}, [], {}
        for rel, lines in reached.items():
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                m = models[rel] = FileModel(rel, fh.read(), filt)
            covered = set(lines)
            for ln in lines:
                node = m.stmt_at(ln)
                if node is None or isinstance(node, DECLARATIONS):
                    continue
                bs, why = m.breaks_for_line(ln, covered)
                if why and why.startswith("filtered:"):
                    filtered[why.split(":", 1)[1]] = filtered.get(why.split(":", 1)[1], 0) + 1
                breaks.extend(bs)
        if model is not None:
            extra = model.write_breaks(models, reached)
            rep["model_breaks"] = len(extra)
            breaks.extend(extra)
        rep["breaks_possible"] = len(breaks)
        rep["filtered_lines_by_rule"] = filtered
        if len(breaks) > max_breaks:   # seeded from content, so the same test gets the same sample
            rng = random.Random(int(hashlib.sha256("|".join(sorted(b.id for b in breaks)).encode()).hexdigest()[:16], 16))
            breaks = rng.sample(breaks, max_breaks)
        breaks.sort(key=lambda b: hashlib.sha256(b.id.encode()).hexdigest())
        order = lambda ts, cm: sorted(ts, key=lambda t: (cm.clean.get(t, {}).get("duration", 0.0), t))

        rows, not_tried, line_aside = [], 0, {}     # line_aside: D-075 item 2
        for b in breaks:
            if time.perf_counter() >= deadline:
                not_tried += 1
                continue
            try:
                rows.append(_one_break(ws, b, models, existing_map, new_map, new_tests, judges, set_aside, early, order, run,
                                       line_aside))
            except _Budget:      # the budget cut this break short: not tried, never a verdict
                not_tried += 1
        rep["breaks_tried"] = len(rows)
        rep["breaks_not_tried"] = not_tried
        unreliable = [x for x in rows if x["existing_unreliable"]]      # D-075 item 2: existing side not judged
        rows_j = [x for x in rows if not x["existing_unreliable"]]
        unique = [x for x in rows_j if x["new_test_catches"] and not x["existing_catch"]]
        repeats = [x for x in rows_j if x["new_test_catches"] and x["existing_catch"]]
        survivors = [x for x in rows_j if not x["existing_catch"] and not x["new_test_catches"]]
        rep["not_judged_unreliable"] = [{k: x.get(k) for k in ("file", "line", "func", "description", "new_test_catches",
                                                               "existing_unreliable", "aside_cap")} for x in unreliable]
        if model is not None and survivors:
            model.judge_equivalent(models, survivors)
        rep.update({"unique": unique, "repeats": len(repeats), "survivors": survivors,
                    "caught_by_new": sum(1 for x in rows if x["new_test_catches"])})
        if early is not None:
            reason = early.pop("reason")
            return finish("rejected", reason, 1, **early)
        if not rows:     # D-074 item 1: no break was tried, so nothing was judged; never "catches nothing"
            if not_tried:
                return finish("not judged", "the budget ran out before any break was tried (0 of %d possible), "
                              "so dyetb measured nothing. Give more time with --budget." % rep["breaks_possible"], BUDGET)
            return finish("not judged", "no break could be made in the code this test runs, so dyetb measured nothing "
                          "(the lines it runs have nothing dyetb can break, or the filter rules skip them)", NOTHING_JUDGED)
        if unique:
            return finish("kept", "catches %d break%s that no existing test catches" % (len(unique), "" if len(unique) == 1 else "s"), 0)
        open_ = [x for x in unreliable if x["new_test_catches"]]
        if open_:        # D-075 item 2: one of these might be a break only this test catches
            return finish("not judged", "it caught no break that no existing test catches among those judged, but it "
                          "catches %s that an existing test runs and that test was set aside as unreliable while "
                          "judging %s, so whether an existing test catches %s is not judged"
                          % (n_(len(open_), "break"), "it" if len(open_) == 1 else "them", "it" if len(open_) == 1 else "them"),
                          NOTHING_JUDGED)
        if not_tried:    # D-074 item 4: a break not tried might be the one only this test catches
            return finish("not judged", "the budget ran out after %d of %d breaks; it caught no break that no existing "
                          "test catches among those, and %d were not tried. Give more time with --budget."
                          % (len(rows), len(rows) + not_tried, not_tried), BUDGET)
        if repeats:
            return finish("rejected", "adds no new catching power: every break it catches, an existing test already catches", 1,
                          advice="This is advice: the test passes and you may still keep it, but it adds no new catching power.")
        return finish("rejected", "catches nothing: it notices none of the breaks tried in the code it runs", 1)
    except Exception as e:     # D-074 item 5
        note_crash(ws, e)
        raise
    finally:
        ws.close()


class _Budget(Exception):
    """The budget cut a run short (D-074 item 4)."""


def _one_break(ws, b, models, existing_map, new_map, new_tests, judges, set_aside, early, order, run, line_aside=None):
    """One break: does the new test catch it, and does an existing test? `run` cuts every pytest run
    to the time left and raises _Budget if the cut stopped it."""
    text = models[b.file].apply(b)
    node = models[b.file].stmt_at(b.line)
    sl = node.lineno if node is not None else b.line
    ex = order([t for t in existing_map.tests_for(b.file, sl) if t in judges and t not in set_aside], existing_map)
    with ws.swap(b.file, text):
        new_caught = False
        if early is None:
            rn = run(new_tests, per_break_timeout(new_tests, new_map), ordered=True)
            new_caught = (rn.timed_out or rn.crashed or bool(rn.missing)
                          or any(rn.tests.get(t, {}).get("outcome") in CAUGHT for t in new_tests))
        ex_caught, ex_by, aside_here, rounds = False, [], [], 0
        while ex:
            if rounds >= MAX_ASIDE_ROUNDS:      # D-075 item 2: capped, the existing side is not judged
                break
            re_ = run(ex, per_break_timeout(ex, existing_map), stop_first=True, ordered=True)
            ex_by = sorted(t for t in ex if re_.tests.get(t, {}).get("outcome") in CAUGHT)
            ex_caught = bool(ex_by) or re_.timed_out or re_.crashed or bool(re_.missing)   # defect 22: as engine.judge
            if not ex_caught:
                break
            # D-038: the catching test must pass on unchanged code, and catch the break again
            chk = ex_by[:1] or ex
            flaky = _fails_clean(ws, b.file, chk, existing_map, run)
            if flaky:
                for t in flaky:
                    if t not in set_aside:
                        set_aside[t] = ASIDE_REASON
                        aside_here.append(t)
                ex = [t for t in ex if t not in set_aside]
                rounds += 1
                continue
            r2 = run(chk, per_break_timeout(chk, existing_map), stop_first=True, ordered=True)
            if not (r2.timed_out or r2.crashed or r2.missing or any(r2.tests.get(t, {}).get("outcome") in CAUGHT for t in chk)):
                ex_caught, ex_by = False, ["<unstable>"]
            break
        if new_caught and not ex_caught:   # a unique catch must repeat too (D-038)
            r3 = run(new_tests, per_break_timeout(new_tests, new_map), ordered=True)
            new_caught = (r3.timed_out or r3.crashed or bool(r3.missing)
                          or any(r3.tests.get(t, {}).get("outcome") in CAUGHT for t in new_tests))
    # D-075 item 2: no existing test caught it after one that runs the line was set aside while judging
    # it: whether an existing test catches it is not judged
    # (tests set aside while judging another break of the same line count too: a line has several breaks)
    line_aside = {} if line_aside is None else line_aside
    seen = line_aside.setdefault((b.file, sl), set())
    seen.update(aside_here)
    unreliable = sorted(seen) if (seen and not ex_caught) else []
    return {**b.to_dict(), "description": b.describe(), "new_test_catches": new_caught,
            "existing_catch": ex_caught, "existing_caught_by": ex_by[:1], "existing_judges": len(ex),
            "existing_unreliable": unreliable, "aside_cap": MAX_ASIDE_ROUNDS if unreliable and rounds >= MAX_ASIDE_ROUNDS else None}


def _fails_clean(ws, rel, tests, cmap, run=None):
    """Tests (of `tests`) that do not pass on the unchanged code. Called while a break is in place:
    the original file is put back for this run, and the break restored afterwards."""
    with open(ws.path(rel), "rb") as fh:
        broken = fh.read()
    orig = ws._originals.get(rel)
    if orig is None:
        return []
    with open(ws.path(rel), "wb") as fh:
        fh.write(orig)
    try:
        r = (run(tests, per_break_timeout(tests, cmap), ordered=True) if run is not None
             else ws.run_pytest(nodeids=tests, timeout=per_break_timeout(tests, cmap), ordered=True))
    finally:
        with open(ws.path(rel), "wb") as fh:
            fh.write(broken)
    return [t for t in tests if r.tests.get(t, {}).get("outcome") != "passed"]


def _print(r, p):
    p("dyetb keep %s: %s" % (r["test_file"], r["verdict"].upper()))
    p("  %s" % r["reason"])
    if r.get("advice"):
        p("  %s" % r["advice"])
    if r.get("failing"):
        f = r["failing"]
        for t in (f if isinstance(f, list) else sorted(f)):
            p("    %s%s" % (t, "" if isinstance(f, list) else "  " + " ".join(f[t])))
    if "breaks_tried" in r and r["reason"].startswith(("catches", "adds no new")):
        p("  %d breaks tried in the code this test runs (of %d possible%s); the new test catches %d; %d of those no existing test catches."
          % (r["breaks_tried"], r["breaks_possible"], ", budget ran out" if r["breaks_not_tried"] else "",
             r["caught_by_new"], len(r["unique"])))
    if r["verdict"] == "kept":
        p("\nBreaks only this test catches:")
        for x in r["unique"][:10]:
            p("  %s:%d in %s(): %s" % (x["file"], x["line"], x["func"], x["description"]))
        if len(r["unique"]) > 10:
            p("  ... and %d more (see --json)" % (len(r["unique"]) - 10))
        p("\n" + r["note"])
    elif r.get("survivors") is not None and r["verdict"] == "rejected":
        surv = [x for x in r["survivors"] if not x.get("equivalent")]
        if surv:
            judged = any("equivalent" in x for x in surv)
            p("\nBreaks no test catches yet, in the code this test runs (aim a test at one of these):")
            if not judged:
                p("  (Without a model, dyetb cannot tell whether some of these behave exactly like the original.)")
            for x in surv[:10]:
                p("  %s:%d in %s(): %s" % (x["file"], x["line"], x["func"], x["description"]))
            if len(surv) > 10:
                p("  ... and %d more (see --json)" % (len(surv) - 10))
    if r.get("not_judged_unreliable"):
        p("\nNot judged: an existing test that runs the line is unreliable (it caught the break, then failed on unchanged code):")
        for x in r["not_judged_unreliable"][:10]:
            ts = x["existing_unreliable"]
            p("  %s:%d in %s(): %s; unreliable: %s%s" % (x["file"], x["line"], x["func"], x["description"], ", ".join(ts[:3]),
                                                       " and %d more" % (len(ts) - 3) if len(ts) > 3 else ""))
        if len(r["not_judged_unreliable"]) > 10:
            p("  ... and %d more (see --json)" % (len(r["not_judged_unreliable"]) - 10))
    if r.get("set_aside"):
        p("\nExisting tests set aside as flaky (they judge nothing): %s" % ", ".join(sorted(r["set_aside"])))
    p("\n" + r["footer"])
