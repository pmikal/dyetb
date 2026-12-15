"""Checks for check_uncertain_case.sh. Usage: check_uncertain_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


r = json.load(open(os.path.join(O, "report.json")))
txt = open(os.path.join(O, "report.txt")).read()
cm = open(os.path.join(O, "action", "comment.md")).read()
f = r.get("findings") or []
ok(open(os.path.join(O, "exit")).read().strip() == "1" and f, "exit 1 with findings (%d)" % len(f))
lab = "checked against the tests in 1 of 2 test files that import this code (50% of the map); the others were not run before the budget ended"
ok(f and all(x.get("checked_against") == lab and x.get("map_percent") == 50 for x in f),
   "every finding is labelled with the map percent: %s" % [x.get("checked_against") for x in f][:1])
ok("Not certain: " + lab + "." in txt, "the text report says Not certain, with the percent")
ok("**Not certain:** " + lab in cm, "the Action's comment says it on the finding")
w = r.get("widening") or {}
ok(w.get("complete") is False and w.get("map_percent") == 50, "the widening record: incomplete, 50%")
print("UNCERTAIN CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
