"""Judging one break: shared by `dyetb check` and `dyetb audit`.

Rules (D-035, D-037, D-038):
 - caught = a judging test fails, errors or times out with the break in place
 - flaky tests do not judge: a test that catches a break is re-run at once on the unchanged
   code; if it does not pass there it is set aside and the break is judged again without it
 - a kill must repeat: the catching test is run again with the same break; if it passes the
   second time the break is "unstable" (shown as a finding, labelled; D-039)
 - D-075 item 2 (reporting only): a break no judge caught, after a test that runs its line was set
   aside while judging it, is "not judged: a test that runs this line is unreliable", naming the
   test, never "no test noticed"; a break that reaches MAX_ASIDE_ROUNDS set-aside rounds is too
"""
import time

CAUGHT = {"failed", "error"}
NOT_TRIED = "not tried (budget)"   # D-074 item 4: the budget ran out before this break was judged
# D-075 item 2 (defect 21): D-038's judging rule stands; only the report changes. A break that no
# judge caught after a test that runs its line was set aside while judging it is not judged, never
# "no test noticed". Nor is a break that needed more than MAX_ASIDE_ROUNDS set-aside rounds.
UNRELIABLE = "not judged: a test that runs this line is unreliable"
ASIDE_REASON = "failed on unchanged code right after catching a break"
MAX_ASIDE_ROUNDS = 5


def _not_tried(n=0):
    return {"status": NOT_TRIED, "caught_by": [], "how": "", "tests_run": n, "timeout_s": 0, "wall_s": 0.0, "results": {}}


def _cap(to, deadline):
    """(timeout, capped): the run's own timeout, cut to the time left in the budget."""
    if deadline is None:
        return to, False
    left = deadline - time.perf_counter()
    return (max(0.5, left), True) if left < to else (to, False)


def judge(run, tests):
    """Was the break caught? Returns (status, killers, how)."""
    if run.timed_out:
        return "caught", ["<timeout>"], "timeout"
    if run.crashed:
        return "caught", ["<crash>"], "pytest did not finish"
    killers = sorted(t for t in tests if run.tests.get(t, {}).get("outcome") in CAUGHT)
    if run.missing:
        return "caught", killers + ["<not collected: %d>" % len(run.missing)], "tests could not be collected"
    if killers:
        how = "error" if all(run.tests[k]["outcome"] == "error" for k in killers) else "fail"
        return "caught", killers, how
    return "survived", [], ""


def run_break(ws, rel, new_text, tests, set_aside, timeout_for, stop_first=True, deadline=None, prior=(),
              line_aside=None, line_key=None):
    """Judge one break (the file `rel` replaced by `new_text`) with `tests` (fastest first).
    `set_aside` (dict) may grow. Returns a dict with status, caught_by, how, tests_run, wall_s, results.
    deadline (perf_counter time): every run is cut to the time left; a break the budget cuts short
    is NOT_TRIED, never "caught" by the cut (D-074 item 4: a judge set aside per run, one at a time,
    once kept a break running an hour past the budget).
    D-075 item 2: a judge of this break set aside while it is judged makes a "survived" verdict
    UNRELIABLE, naming the test. prior: tests from an earlier judging of this break (its catchers and
    those set aside then), for a re-judging after one of them was set aside. line_aside[line_key]:
    tests set aside while judging another break of the same line (a line can have several breaks);
    they count too ("set aside while judging that line's break", D-075). MAX_ASIDE_ROUNDS set-aside
    rounds in one call stop the judging, and the break is UNRELIABLE too."""
    r = _run_break(ws, rel, new_text, tests, set_aside, timeout_for, stop_first, deadline,
                   list(prior) + sorted((line_aside or {}).get(line_key, ())))
    if line_aside is not None and r.get("aside_here"):
        line_aside.setdefault(line_key, set()).update(r["aside_here"])
    return r


def _run_break(ws, rel, new_text, tests, set_aside, timeout_for, stop_first, deadline, prior):
    rounds, before = 0, set(set_aside)
    here = lambda: sorted({t for t in set_aside if t not in before} | {t for t in prior if t in set_aside})
    while True:
        use = [t for t in tests if t not in set_aside]
        if not use and here():
            return _unreliable(here(), 0)
        if not use:
            return {"status": "only set-aside tests", "caught_by": [], "how": "", "tests_run": 0,
                    "timeout_s": 0, "wall_s": 0.0, "results": {}}
        if rounds >= MAX_ASIDE_ROUNDS:
            return _unreliable(here(), len(use), capped=True)
        if deadline is not None and time.perf_counter() >= deadline:
            return _not_tried(len(use))
        to, capped = _cap(timeout_for(use), deadline)
        with ws.swap(rel, new_text):
            run = ws.run_pytest(nodeids=use, timeout=to, stop_first=stop_first, ordered=True)
        if capped and run.timed_out:
            return _not_tried(len(use))
        status, killers, how = judge(run, use)
        if status == "caught":
            flaky = _flaky_judge(ws, killers, use, set_aside, timeout_for, deadline)
            if flaky is None:
                return _not_tried(len(use))
            if flaky:
                rounds += 1
                continue
        if status == "caught":
            again = [k for k in killers if not k.startswith("<")][:1] or use
            to2, capped2 = _cap(timeout_for(again), deadline)
            with ws.swap(rel, new_text):
                r2 = ws.run_pytest(nodeids=again, timeout=to2, stop_first=stop_first, ordered=True)
            if capped2 and r2.timed_out:
                return _not_tried(len(use))
            if judge(r2, again)[0] != "caught":
                status, how = "unstable", "caught on the first run, not on the second"
        if status == "survived" and here():
            return {**_unreliable(here(), len(use)), "wall_s": round(run.wall, 2),
                    "results": {t: run.tests.get(t, {}).get("outcome", "not run") for t in use}}
        return {"aside_here": here(), "status": status, "caught_by": killers, "how": how, "tests_run": len(use),
                "timeout_s": round(to, 1), "wall_s": round(run.wall, 2),
                "results": {t: run.tests.get(t, {}).get("outcome", "not run") for t in use}}


def _unreliable(aside, n, capped=False):
    return {"status": UNRELIABLE, "caught_by": [], "how": "", "tests_run": n, "timeout_s": 0, "wall_s": 0.0,
            "results": {}, "unreliable_tests": aside, "aside_here": aside,
            "aside_cap": MAX_ASIDE_ROUNDS if capped else None}


def _flaky_judge(ws, killers, tests, set_aside, timeout_for, deadline=None):
    """True if a catching test was set aside (it does not pass on unchanged code), False if not,
    None if the budget cut the check short."""
    real = [k for k in killers if not k.startswith("<")]
    check = real[:1] if real else tests
    to, capped = _cap(timeout_for(check), deadline)
    r = ws.run_pytest(nodeids=check, timeout=to, ordered=True)
    if capped and r.timed_out:
        return None
    new = False
    for t in check:
        o = "timeout" if r.timed_out else r.tests.get(t, {}).get("outcome", "not run")
        if o != "passed" and t not in set_aside:
            set_aside[t] = "%s: %s" % (ASIDE_REASON, o)
            new = True
    return new
