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
lab = "checked against the tests in 1 of 2 test files that import this code (50% of the map); the others were not run before the mapping share of the budget ended (--map-share)"
full = lab + "; 1 test file that imports this code was not mapped"
ok(f and all(x.get("checked_against") == full and x.get("map_percent") == 50 and x.get("unmapped_test_files") == 1
             and x.get("certain") is False for x in f),
   "every finding is labelled not certain with the map percent and the unmapped importers: %s" % [x.get("checked_against") for x in f][:1])
ok(r.get("findings_count") == {"certain": 0, "not_certain": len(f)}, "findings_count counts them as not certain (%s)" % r.get("findings_count"))
ok("Not certain: " + full + "." in txt, "the text report says Not certain, with the percent and the unmapped importers")
ok("**Not certain:** " + lab in cm, "the Action's comment says it on the finding")
w = r.get("widening") or {}
ok(w.get("complete") is False and w.get("map_percent") == 50, "the widening record: incomplete, 50%")
print("UNCERTAIN CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
