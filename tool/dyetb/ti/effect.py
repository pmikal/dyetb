"""`dyetb report`: what the judged breaks in an index say about the tests. Evidence, not proof: a test that detected none of
the breaks it ran against may be the only one to notice a fault nobody tried. Nothing here is a reason to delete a test
without reading it, and dyetb never deletes one."""
import sys
from collections import defaultdict

from .index import Index, IndexError_, unpack

MIN_BREAKS = 5          # breaks a test must have run against before anything is said about it
MIN_TOTAL = 10          # judged breaks in the index before anything is said at all
SLOW_S, SLOW_SHARE = 0.5, 0.1       # expensive: at least this long and among the slowest tenth
NOTE = ("Evidence from the breaks tried so far, not proof. A test named here can still be the only one to notice a fault that was never "
        "tried. Read a test before you change or remove it; dyetb never removes one.")


def add_parser(sub, index_path):
    p = sub.add_parser("report", help="what the breaks judged so far say about the tests (evidence, not proof)")
    p.add_argument("--path", default=".", help="repository root")
    p.add_argument("--index", help="default .dyetb/index.sqlite")
    p.add_argument("--json", dest="json_path", nargs="?", const="-", help="write the JSON here (no value: standard output)")
    p.add_argument("--limit", type=int, default=10, help="entries per list in the text (default 10; the JSON has all)")
    p.set_defaults(handler=lambda a: run(a, index_path))


def run(a, index_path):
    from .commands import _emit
    try:
        d = report(Index(index_path(a)))
    except IndexError_ as e:
        print("dyetb could not run: %s" % e, file=sys.stderr)
        return 2
    return _emit(a, d, 0, text(d, a.limit))


def report(ix):
    """Every break counts once, with its newest judging; `versions` says how many contents of the function were tried."""
    db = ix.db
    have = db.execute("SELECT 1 FROM sqlite_master WHERE name='brk'").fetchone()
    rows = db.execute("SELECT k.bid, p.p, k.unit, k.h, k.op, k.cls, k.line, k.ev, k.det, k.conf, k.bad, k.gap, r.stop_first, r.tool FROM brk k JOIN brun r ON r.id=k.run "
                      "JOIN path p ON p.id=k.path ORDER BY r.started DESC, k.id DESC").fetchall() if have else []
    names = dict(db.execute("SELECT id, n FROM btest")) if have else {}
    sets = {i: frozenset(unpack(b)) for i, b in db.execute("SELECT id, b FROM bset")} if have else {}
    known = {n: (d, r, f, x) for n, d, r, f, x in db.execute("SELECT n, dur, runs, fails, flips FROM test")}
    ran, hit, whole = defaultdict(set), defaultdict(set), {}
    funcs, seen, bad = defaultdict(lambda: defaultdict(set)), set(), defaultdict(set)
    for bid, p, unit, h, op, cls, line, ev, det, conf, flaky, gap, first, tool in rows:
        for t in sets[flaky]:
            bad[t].add(bid)
        if tool == "check" and (p, bid) not in seen:
            f = funcs[(p, unit)]
            f[cls].add(bid if op else line)
            f["versions"].add(h)
        # the tests of an older judging of the same break are evidence too: they ran against it
        for t in sets[ev] - sets[det]:
            ran[t].add(bid)
        for t in sets[det]:
            ran[t].add(bid)
            hit[t].add(bid)
        if (p, bid) not in seen and not first and not gap and tool == "check" and sets[det]:
            whole[bid] = sets[det]      # every judging test ran, not only up to the first detection or a file that failed to import
        seen.add((p, bid))
    judged = {b for bs in ran.values() for b in bs}
    tried = {(r[1], r[0]) for r in rows if r[4]}
    d = {"evidence": {"breaks": len(tried), "breaks_with_named_tests": len(judged), "tests": len(ran), "breaks_run_against_all_tests": len(whole), "check_runs":
                      db.execute("SELECT count(*) FROM brun").fetchone()[0] if have else 0,
                      "min_breaks_per_test": MIN_BREAKS, "min_breaks": MIN_TOTAL}, "note": NOTE, "enough_evidence": len(judged) >= MIN_TOTAL}
    enough = {t for t in ran if len(ran[t]) >= MIN_BREAKS} if d["enough_evidence"] else set()
    d["evidence"]["tests_with_enough"] = len(enough)
    dur = lambda t: round(known.get(names[t], (0.0,))[0], 3)        # noqa: E731
    d["no_detection"] = [{"test": names[t], "breaks_run_against": len(ran[t]), "detected": 0, "duration_s": dur(t)}
                         for t in sorted(enough, key=lambda t: (-len(ran[t]), names[t])) if not hit[t]]
    # who else detects a break is only known where every test was run (dyetb check --all-tests)
    only, sig = defaultdict(set), defaultdict(set)
    if d["enough_evidence"]:
        for b, ts in whole.items():
            for t in ts:
                sig[t].add(b)
            if len(ts) == 1:
                only[next(iter(ts))].add(b)
    d["unique_detection"] = [{"test": names[t], "unique_breaks": sorted(bs), "of_breaks_run_against_all_tests": len(whole)}
                             for t, bs in sorted(only.items(), key=lambda kv: (-len(kv[1]), names[kv[0]]))]
    groups = defaultdict(list)
    for t, bs in sig.items():
        # the same breaks detected, and the same breaks tried
        if len(bs) >= MIN_BREAKS:
            groups[(frozenset(bs), frozenset(ran[t] & whole.keys()))].append(t)
    d["identical_detection"] = [{"tests": sorted(names[t] for t in ts), "same_breaks_detected": len(k[0]), "same_breaks_run_against": len(k[1])}
                                for k, ts in sorted(groups.items(), key=lambda kv: -len(kv[1])) if len(ts) > 1]
    ds = sorted((dur(t) for t in ran), reverse=True)
    limit = max(SLOW_S, ds[max(0, int(len(ds) * SLOW_SHARE) - 1)]) if ds else SLOW_S
    d["expensive_low_value"] = []
    for t in sorted(enough, key=lambda t: -dur(t)):
        others = bool(sig[t]) and not only[t] and sig[t] == hit[t]      # all it detected, others detected too
        if dur(t) >= limit and (not hit[t] or others):
            d["expensive_low_value"].append({"test": names[t], "duration_s": dur(t), "breaks_run_against": len(ran[t]), "detected": len(hit[t]),
                                             "detected_by_it_alone": 0})
    aside = defaultdict(list)
    for t, why in db.execute("SELECT test, why FROM baside") if have else ():
        aside[names[t]].append(why)
    for t, bs in bad.items():
        aside[names[t]].append("failed on unchanged code after detecting a break (%d breaks)" % len(bs))
    d["unreliable"] = [{"test": n, "runs": known.get(n, (0, 0, 0, 0))[1], "different_outcomes_on_same_code": known.get(n, (0, 0, 0, 0))[3],
                        "set_aside": len(aside.get(n, ())), "why": sorted(set(aside.get(n, ())))[:3]}
                       for n in sorted({n for n, k in known.items() if k[3]} | {n for n, ws in aside.items() if any("skipped" not in w and "xfailed" not in w for w in ws)})]
    weak = []
    for (p, u), f in funcs.items():
        s, c, un = len(f["survived_subset"]), len(f["survived_complete"]), len(f["uncovered"])
        if s + c + un:
            weak.append({"file": p, "function": u, "survived_subset": s, "survived_complete": c, "uncovered_lines": un,
                         "detected": len(f["detected_by_existing"]), "versions": len(f["versions"])})
    d["weak_protection"] = sorted(weak, key=lambda w: (-w["survived_complete"] - w["survived_subset"], -w["uncovered_lines"], w["file"], w["function"]))
    d["counts"] = {k: len(d[k]) for k in ("no_detection", "unique_detection", "identical_detection", "expensive_low_value", "unreliable", "weak_protection")}
    return d


def text(d, limit=10):
    e, L = d["evidence"], []
    L.append("dyetb report: %d breaks judged in %d runs; %d tests ran to a result against %d of them." % (
        e["breaks"], e["check_runs"], e["tests"], e["breaks_with_named_tests"]))
    if e["breaks"] > e["breaks_with_named_tests"]:
        L.append("The others stopped pytest before any test gave a result: detected, but by no test in particular.")

    def part(title, rows, line):
        if rows:
            L.extend(["", title] + ["  " + line(r) for r in rows[:limit]] + (["  and %d more (--json)" % (len(rows) - limit)] if len(rows) > limit else []))
    if not d["enough_evidence"]:
        L.append("Not enough evidence about the tests yet: at least %d breaks judged by named tests are needed. Each `dyetb check` adds some; merge them with "
                 "`dyetb merge .dyetb/records`." % e["min_breaks"])
    else:
        L.append("%d tests ran against at least %d breaks; about the others there is not enough evidence." % (e["tests_with_enough"], e["min_breaks_per_test"]))
    part("Ran the code but detected none of the breaks tried (what do they assert?):", d["no_detection"],
         lambda r: "%s  0 of %d breaks" % (r["test"], r["breaks_run_against"]))
    part("Detected a break no other test detected:", d["unique_detection"],
         lambda r: "%s  alone on %d of %d breaks" % (r["test"], len(r["unique_breaks"]), r["of_breaks_run_against_all_tests"]))
    part("Detected exactly the same breaks (possible overlap, not proof of it):", d["identical_detection"],
         lambda r: "%d breaks each: %s" % (r["same_breaks_detected"], ", ".join(r["tests"][:4]) + (" and %d more" % (len(r["tests"]) - 4) if len(r["tests"]) > 4 else "")))
    part("Slow, with no detection of their own seen so far:", d["expensive_low_value"],
         lambda r: "%s  %.1f s, detected %d of %d breaks, none alone" % (r["test"], r["duration_s"], r["detected"], r["breaks_run_against"]))
    if d["enough_evidence"] and not e["breaks_run_against_all_tests"]:
        L += ["", "Who else detects a break is not known: every check stopped at the first detection. `dyetb check --all-tests` records that."]
    part("Unreliable (they undermine every result they take part in):", d["unreliable"],
         lambda r: "%s  %d different outcomes on the same code in %d runs, set aside %d times" % (
             r["test"], r["different_outcomes_on_same_code"], r["runs"], r["set_aside"]))
    part("Functions with weak protection:", d["weak_protection"],
         lambda r: "%s %s()  %d breaks survived (%d of them every test that could not be ruled out), %d changed lines no test runs, %d detected" % (
             r["file"], r["function"], r["survived_subset"] + r["survived_complete"], r["survived_complete"], r["uncovered_lines"], r["detected"]))
    return "\n".join(L + ["", d["note"]])

