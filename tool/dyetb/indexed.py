"""The steps `dyetb check` adds when there is an index of recorded test runs (ti/breaks.py).

 Early     before the coverage map: a few tests that ran the changed functions before are run once with coverage, then
           against the breaks of the lines they reach. One reliable detection settles a break, whatever the age of the
           index. No detection settles nothing: the break goes on to the usual steps, which judge it as without an index
 complete  after them, with an index that is current: a surviving break is run against every test the recorded
           dependencies cannot rule out. Only then is it "survived_complete"

The classes of the results (`verdicts` in the JSON) are made here too, with or without an index."""
import os
import time

from .covmap import CovMap, read_lines
from .engine import NOT_TRIED, UNRELIABLE

# Tests tried per changed function before the coverage map is made: recorded ones, then some that are not in the index
# (new tests often come with the change they test; how long they take is not known, so they get a round of their own)
ROUNDS = ((8, False), (16, True), (32, False))
SCREEN_RUNS = 3         # as check.SCREEN_RUNS: passing runs on unchanged code a detecting test must have
SHARE = 0.5             # of the time left: the early step never takes more


class Early:
    def __init__(self, ws, ev, models, changes, set_aside, deadline, pg, run_break, timeout_for, use_fork):
        self.ws, self.ev, self.models, self.changes, self.set_aside = ws, ev, models, changes, set_aside
        self.deadline, self.pg, self.run_break, self.timeout_for, self.use_fork = deadline, pg, run_break, timeout_for, use_fork
        self.done, self.tests, self.screened, self.server = {}, {}, set(), None      # done: (file, line) -> result
        self.map = CovMap(clean={}, lines={}, import_only={}, measured_files={}, wall=0.0, startup=0.0)
        self.first = None       # when the first break was settled, and after how many runs
        self.info = {"tests_tried": 0, "detected": 0, "rounds": 0, "clean_s": 0.0, "breaks_s": 0.0, "confirm_s": 0.0}

    def targets(self, declarations, in_function):
        """(break if every body is covered, statement, unit) of each changed line inside a function."""
        out = []
        for rel, lines in self.changes.items():
            m = self.models[rel]
            for ln in lines:
                node = m.stmt_at(ln)
                if node is None or isinstance(node, declarations) or m.arid_reason(node) or not in_function(m, node):
                    continue
                b, _ = m.break_for_line(ln, None)
                if b is not None:
                    out.append((b, node, (rel, self.ev.unit(rel, ln))))
        return out

    def run(self, targets, order):
        """Try the breaks, in the order given by `order`, with the likely tests of their functions."""
        end = time.perf_counter() + SHARE * (self.deadline - time.perf_counter())
        likely = self.ev.likely({u for _, _, u in targets})
        used = {}
        fresh = self.ev.new if len(self.ev.new) <= len(self.ev.collected) // 2 else []      # else it is an index of something else
        for size, unknown in ROUNDS:
            todo = [t for t in targets if (t[0].file, t[0].line) not in self.done]
            new = {u: pick([t for t in (fresh if unknown else likely.get(u, ())) if t not in used.get(u, ())], size) for u in {t[2] for t in todo}}
            for u, ts in new.items():
                used.setdefault(u, set()).update(ts)
            run = sorted({t for ts in new.values() for t in ts} - self.map.clean.keys())
            now = time.perf_counter()
            if now >= end:
                break
            if not any(new.values()):
                continue
            self.info["rounds"] += 1
            if run and not self._timed("clean_s", self._clean, run, now + (end - now) / 4 if unknown else end):
                continue
            for b, node, u in order(todo):
                if time.perf_counter() >= end:
                    break
                self._timed("breaks_s", self._try, b, node, new.get(u) or ())
                if self.first is None and self.done:
                    self._timed("confirm_s", self._confirm_all)     # the others together at the end
        self._timed("confirm_s", self._confirm_all)
        self.info.update(tests_tried=len(self.map.clean), detected=len(self.done))

    def _timed(self, key, f, *a):
        t = time.perf_counter()
        r = f(*a)
        self.info[key] = round(self.info[key] + time.perf_counter() - t, 2)
        return r

    def _clean(self, tests, end):
        """One run on unchanged code, with coverage: which of them exist, pass, and reach which line."""
        self.pg.note("index: trying %d tests" % len(tests))
        data, src = os.path.join(self.ws.tmp, "early%d.data" % self.info["rounds"]), list(self.changes)
        r = self.ws.run_pytest(nodeids=tests, timeout=max(1.0, end - time.perf_counter()), cov_data=data,
                               cov_include=[self.ws.path(p) for p in src], per_test=True)
        if r.timed_out or r.crashed:
            return False
        lines, imp, meas = read_lines(self.ws, data, src, shared=r.shared)
        for p, per in lines.items():
            for ln, ts in per.items():
                self.map.lines.setdefault(p, {}).setdefault(ln, set()).update(ts)
        for p, ls in imp.items():
            self.map.import_only.setdefault(p, set()).update(ls)
        self.map.measured_files.update(meas)
        self.map.clean.update(r.tests)
        self.map.startup = max(0.0, r.wall - sum(t.get("duration", 0.0) for t in r.tests.values()))
        for t, v in r.tests.items():
            if v["outcome"] in ("failed", "error", "timed out"):
                self.set_aside.setdefault(t, "first run (tests the index suggested) on unchanged code: %s" % v["outcome"])
        if self.use_fork and self.ws.server is None:
            self.server = self.ws.start_server(r.modules)
        return True

    def _try(self, b, node, tests):
        m = self.models[b.file]
        reach = self.map.tests_for(b.file, node.lineno)
        tests = [t for t in tests if t in reach and t not in self.set_aside and self.map.clean[t]["outcome"] == "passed"]
        if not tests:
            return
        b, _ = m.break_for_line(b.line, self.map.covered_lines(b.file))
        if b is None:       # a body no test ran so far: the full map decides
            return
        x = self.run_break(b, tests)
        if x["status"] == "caught":
            self.done[(b.file, b.line)] = dict(x, by_index=True)
            self.tests[b.id] = (b, tests)

    def _confirm_all(self):
        """A detecting test counts after the same screening as any judge: SCREEN_RUNS passing runs on unchanged code,
        each in a new process. The break of one that fails there is open again."""
        judges = {k: [t for t in x["caught_by"] if not t.startswith("<")] or self.tests[x["id"]][1] for k, x in self.done.items()}
        self.screen({t for ts in judges.values() for t in ts})
        for k, ts in judges.items():
            if not all(t in self.screened for t in ts):
                self.tests.pop(self.done.pop(k)["id"])
        if self.done and self.first is None:
            self.first = (time.perf_counter(), len(self.ws.counts), sum(self.ws.counts))

    def screen(self, tests):
        todo = sorted(set(tests) - self.screened - self.set_aside.keys())
        for i in range(SCREEN_RUNS):
            left = self.deadline - time.perf_counter()
            if not todo or left <= 1:
                return
            to = min(left, max(60.0, self.timeout_for(todo)))
            r = self.ws.run_pytest(nodeids=todo, timeout=to, fresh=True, per_test=True)
            if r.timed_out:
                return
            for t in todo:
                o = r.tests.get(t, {}).get("outcome", "not run")
                if o != "passed":
                    self.set_aside.setdefault(t, "run %d of %d on unchanged code: %s" % (i + 1, SCREEN_RUNS, o))
            todo = [t for t in todo if t not in self.set_aside]
        self.screened.update(todo)

    def again(self, b, tests, prior):
        """A break settled early whose detecting test proved unreliable later: judged by the tests known to reach it."""
        self.screen(tests)
        x = dict(self.run_break(b, [t for t in tests if t in self.screened or t in self.set_aside], prior), by_index=True)
        if x["status"] in ("survived", "unstable"):
            x["checked_against"] = "only %d tests the index suggested were run against it" % x["tests_run"]
        return x

    def open_files(self, declarations):
        """Changed files that still have a line to judge or to place (reached by a test or not)."""
        out = []
        for rel, lines in self.changes.items():
            m, cov = self.models[rel], self.map.covered_lines(rel)
            for ln in lines:
                node = m.stmt_at(ln)
                if node is None or isinstance(node, declarations) or m.arid_reason(node) or (rel, ln) in self.done:
                    continue
                if any(self.map.clean[t]["outcome"] == "passed" for t in self.map.tests_for(rel, node.lineno)):
                    b, why = m.break_for_line(ln, cov)
                    if b is None and "uncovered-body" not in why:
                        continue
                out.append(rel)
                break
        return out

    def to_judge(self, rel, covered):
        """The first lines of the changed statements that still need reliable tests."""
        m, out = self.models[rel], set()
        for ln in self.changes[rel]:
            if (rel, ln) not in self.done:
                b, why = m.break_for_line(ln, covered)
                if b is not None or "uncovered-body" in why:
                    out.add(m.stmt_start(ln))
        return out

    def merge_into(self, cmap):
        for t, r in self.map.clean.items():
            cmap.clean.setdefault(t, r)
        for rel, per in self.map.lines.items():
            dst = cmap.lines.setdefault(rel, {})
            for ln, ts in per.items():      # replaced, not changed in place: line sets may be shared
                dst[ln] = ts | dst.get(ln, set())
        for rel, ls in self.map.import_only.items():
            cmap.import_only[rel] = (cmap.import_only.get(rel, set()) | ls) - set(cmap.lines.get(rel, {}))
        cmap.startup = cmap.startup or self.map.startup


def pick(tests, size):
    """The first `size`, at most two cases of one parametrized test while others are left."""
    n, first, rest = {}, [], []
    for t in tests:
        k = t.split("[", 1)[0]
        n[k] = n.get(k, 0) + 1
        (first if n[k] <= 2 else rest).append(t)
    return (first + rest)[:size]


def required_files(ev, models, changes, open_, declarations, in_function):
    """With a current index: the test files the open lines need, and the changed files where only the import graph can say
    (a line that runs at import, a function no recorded test ran)."""
    files, graph = set(), []
    for rel in open_:
        for ln in changes[rel]:
            node = models[rel].stmt_at(ln)
            if node is None or isinstance(node, declarations) or models[rel].arid_reason(node):
                continue
            tests, _ = ev.required(rel, ev.unit(rel, ln)) if in_function(models[rel], node) else (None, "")
            if tests is None:
                graph.append(rel)
                break
            files |= {t.split("::", 1)[0] for t in tests}
    return files, graph


def complete(report, ws, ev, models, cmap, breaks, tests_of, set_aside, deadline, pg, run_break, judges_for, screen, timeout_for):
    """Run each surviving break against every test the index cannot rule out for it, and say if that was all of them."""
    surv = [i for i, x in enumerate(breaks) if x["status"] == "survived" and x["id"] in tests_of]
    if not surv:
        return
    pg.phase("completing", "%d survivors against every test the index cannot rule out" % len(surv))
    need = {}
    for i in surv:
        x = breaks[i]
        b, u = tests_of[x["id"]][0], ev.unit(x["file"], x["line"])
        tests, why = ev.required(x["file"], u)
        if tests is not None and not ev.body_only(x["file"], u, models[x["file"]].apply(b)):
            tests, why = None, "the break changes code that runs at import"
        if tests is None:
            x["not_complete"] = why
        else:
            need[i] = tests
    clean = lambda t: cmap.clean.get(t, {}).get("outcome")       # noqa: E731
    fresh = {t for i, ts in need.items() for t in ts - breaks[i]["results"].keys() if clean(t) == "passed" and t not in set_aside}
    screened = screen(sorted(fresh)) if fresh else True
    for i, tests in need.items():
        x, b = breaks[i], tests_of[breaks[i]["id"]][0]
        x["cannot_rule_out"] = len(tests)
        more = [t for t in judges_for(tests) if t not in x["results"]]
        if not screened or time.perf_counter() >= deadline:
            x["not_complete"] = "the budget ran out before all %d tests that could detect it were run" % len(tests)
            continue
        if more:
            r = run_break(b, more)
            if r["status"] in ("caught", "unstable"):
                tests_of[b.id] = (b, sorted(set(tests_of[b.id][1]) | set(more)))
                breaks[i] = {**r, "results": {**x["results"], **r["results"]}, "tests_run": x["tests_run"] + r["tests_run"], "rescued_by_index": True}
                continue
            if r["status"] == NOT_TRIED:
                x["not_complete"] = "the budget ran out before all %d tests that could detect it were run" % len(tests)
                continue
            x = breaks[i] = {**x, "results": {**x["results"], **r["results"]}, "tests_run": x["tests_run"] + r["tests_run"]}
            if r["status"] == UNRELIABLE:
                x.update(status=UNRELIABLE, unreliable_tests=r.get("unreliable_tests"), aside_cap=r.get("aside_cap"))
                continue
        left = {t for t in tests if x["results"].get(t) != "passed"}
        # a test that already fails cannot detect anything by failing; one that is skipped may start to run
        left -= {t for t in left if t in ev.failing and clean(t) in ("failed", "error")}
        idle = sorted(t for t in left if clean(t) in ("skipped", "xfailed"))
        if idle:
            with ws.swap(b.file, models[b.file].apply(b)):
                r = ws.run_pytest(nodeids=idle, timeout=min(timeout_for(idle), max(0.5, deadline - time.perf_counter())), ordered=True)
            if not (r.timed_out or r.crashed):
                left -= {t for t in idle if r.tests.get(t, {}).get("outcome") == clean(t)}
        if left:
            x["not_complete"] = "%d tests that could detect it gave no reliable result (%s)" % (len(left), ", ".join(sorted(left)[:3]))
        else:
            x["complete"] = True
    for i in surv:
        x = breaks[i]
        if x["status"] == "survived" and x.get("not_complete"):
            x["checked_against"] = "; ".join(filter(None, (x.get("checked_against"), x["not_complete"])))


# ---- classes ------------------------------------------------------------------------------------------
LINES = (("unreached", "uncovered", "no test runs this line"),
         ("import_only", "uncovered", "it runs only when the module is imported, never inside a test"),
         ("only_set_aside_tests", "flaky_or_invalid", "only tests that do not pass reliably on unchanged code run it"),
         ("only_failing_tests", "flaky_or_invalid", "only tests that already fail run it"),
         ("not_tried_budget", "inconclusive", "budget: the break was not tried"),
         ("unreached_budget", "inconclusive", "budget: not reached by the tests checked so far"),
         ("not_judged_map", "inconclusive", "budget: the coverage map is not complete"),
         ("not_judged_deferred", "inconclusive", "budget: a test file that imports this code was deferred"),
         ("not_judged_uncollected", "inconclusive", "error: a test file that imports this code failed to collect"))


def classify(x):
    """(class, why) of a judged break."""
    s = x["status"]
    if s == "caught":
        return "detected_by_existing", x.get("how") or "fail"
    if s == "survived" and x.get("complete"):
        return "survived_complete", "every test the recorded dependencies cannot rule out was run against it"
    if s == "survived":
        return "survived_subset", x.get("checked_against") or "the tests that run this line were run against it; that does not rule out the others"
    if s == "unstable":
        return "flaky_or_invalid", "a test failed with the break once and passed with it the second time"
    if s == UNRELIABLE:
        return "flaky_or_invalid", "a test that runs this line is unreliable"
    if s == NOT_TRIED:
        return "inconclusive", "budget: the break was not judged to the end"
    if s.startswith("not judged"):
        return "inconclusive", ("error" if "failed to collect" in s else "budget") + s[len("not judged"):]
    return "flaky_or_invalid", s


def verdicts(breaks, files, unfinished=()):
    """One entry per judged break and per changed line that has none. unfinished: lines a run that ended early left open."""
    out, seen = [], set()
    for x in breaks:
        x["class"], x["class_why"] = classify(x)
        res = x.get("results") or {}
        out.append({"id": x["id"], "file": x["file"], "line": x["line"], "class": x["class"], "why": x["class_why"],
                    "tests_evaluated": sum(1 for o in res.values() if o in ("passed", "failed", "error")),
                    "detected_by": [t for t in x.get("caught_by", ()) if not t.startswith("<")], "cannot_rule_out": x.get("cannot_rule_out")})
        seen.add((x["file"], x["line"]))
    for rel, fr in files.items():
        for key, cls, why in LINES:
            for ln in fr.get(key) or ():
                if (rel, ln) not in seen:
                    seen.add((rel, ln))
                    out.append({"id": None, "file": rel, "line": ln, "class": cls, "why": why})
    for rel, ln in unfinished:
        if (rel, ln) not in seen:
            out.append({"id": None, "file": rel, "line": ln, "class": "inconclusive", "why": "budget: the check ended before this line was judged"})
    return sorted(out, key=lambda v: (v["file"], v["line"], v["id"] or ""))


def evidence_rows(breaks, vs, ev):
    """What the judged breaks and uncovered lines leave for the next index (ti/breaks.write)."""
    by, out = {x["id"]: x for x in breaks}, []
    for v in vs:
        if v["class"] == "inconclusive":
            continue
        x, u = by.get(v["id"], {}), ev.unit(v["file"], v["line"])
        res = x.get("results") or {}
        out.append({"id": v["id"] or "line:%s:%d" % (v["file"], v["line"]), "file": v["file"], "line": v["line"], "unit": u,
                    "hash": ev.file_units(v["file"]).units.get(u), "operator": x.get("operator"), "class": v["class"], "why": v["why"],
                    "passed": [t for t, o in res.items() if o == "passed"], "not_run": sum(1 for o in res.values() if o == "not run"), "detected": v.get("detected_by", ()),
                    "confirmed": x.get("confirmed_catches") or (), "unreliable": x.get("unreliable_tests") or x.get("aside_here") or ()})
    return out
