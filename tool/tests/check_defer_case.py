"""Checks for check_defer_case.sh. Usage: check_defer_case.py OUTDIR"""
import json
import os
import re
import sys

O = sys.argv[1]
fails = []
HEAVY = "tests/test_heavy.py"


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(name):
    try:
        with open(os.path.join(O, name)) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def text(name):
    try:
        with open(os.path.join(O, name)) as fh:
            return fh.read()
    except OSError:
        return ""


w1, c1, w2, c2 = load("warm1.json"), load("check1.json"), load("warm2.json"), load("check2.json")
e1 = text("warm1.err")
ok((w1.get("deferred") or {}).get("files") == [HEAVY], "warm-up defers the slowest file: %s" % (w1.get("deferred") or {}).get("files"))
ok("deferred to a later warm-up: 1 test files (6 tests), not mapped now: " + HEAVY in e1, "the progress lists it")
ok("--defer tests/nothing_*.py matches no test file" in e1, "a pattern that matches nothing is named")
ok(re.search(r"coverage map: batch 1 of \d+ mapped in .+ start-up\): slowest tests/", e1) is not None,
   "per-batch time and slowest files in the progress")
ok(w1.get("warm", {}).get("complete") and HEAVY not in json.dumps(w1.get("map", {})) and w1["map"]["files_mapped"] == 2,
   "the other two files are mapped, the warm-up completes")
out1 = text("warm1.txt")
ok("Deferred to a later warm-up, not mapped yet: 1 test files (tests/test_heavy.py)" in out1, "the summary lists the deferred file")
ok("Time of every test file: " in out1 and "Slowest test files mapped in this run:" in out1, "the summary points to the times report")
t1 = load("times1.json")
rows = {r["file"]: r for r in t1.get("files", [])}
ok(set(rows) == {HEAVY, "tests/test_calc.py", "tests/test_misc.py"} and rows[HEAVY]["deferred"]
   and rows[HEAVY]["source"].startswith("deferred") and rows["tests/test_calc.py"]["source"] == "mapped in this run",
   "times report (--times-report copy): %s" % {f: r["source"] for f, r in rows.items()})
ok("seconds  " in text("times1.txt") and HEAVY in text("times1.txt"), "times report as text in the cache")
ok(load("deferred1.json").get("files") == [HEAVY], "the cache remembers the deferred file")
nj = c1.get("not_judged_deferred") or {}
cl = (c1.get("files") or {}).get("dc/calc.py", {})
ok((c1.get("deferred") or {}).get("files") == [HEAVY] and HEAVY not in json.dumps(c1.get("map", {}).get("not_passing_clean", [])),
   "check does not run the deferred file")
ok(nj.get("lines", 0) >= 3 and not cl.get("unreached") and cl.get("not_judged_deferred"),
   "clamp()'s lines are not judged (deferred), not 'no test runs': %s, unreached %s" % (cl.get("not_judged_deferred"), cl.get("unreached")))
ct1 = text("check1.txt")
ok("not judged: a test file that imports them was deferred and is not mapped yet" in ct1 and "deferred: " + HEAVY in ct1,
   "the check report says why, naming the file")
ok(text("check1.exit").strip() == "4" and not c1.get("findings"), "not a pass, nothing judged, no finding (exit %s)" % text("check1.exit").strip())
ok(w2.get("warm", {}).get("complete") and w2["map"]["from_cache"] == 2 and w2["map"]["files_mapped"] == 3,
   "a warm-up without --defer maps the deferred file")
ok(load("deferred2.json").get("files") == [], "and the deferred list is empty again")
cl2 = (c2.get("files") or {}).get("dc/calc.py", {})
ok(not c2.get("not_judged_deferred") and not cl2.get("not_judged_deferred")
   and any(b["func"] == "clamp" and b["status"] == "caught" for b in c2.get("breaks", [])),
   "the next check judges clamp(): %s" % sorted({b["status"] for b in c2.get("breaks", []) if b["func"] == "clamp"}))
print("DEFER CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
