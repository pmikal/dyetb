"""Checks for check_import_break_case.sh. Usage: check_import_break_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


for jobs in (1, 2):
    with open(os.path.join(O, "jobs%d.json" % jobs)) as fh:
        r = json.load(fh)
    at = {b["line"]: b for b in r["breaks"] if b["file"] == "shop/cart.py"}
    label, idle = at.get(2, {}), at.get(7, {})
    ok(label.get("status") == "caught", "%d job(s): the break that stops test_imported.py from being imported is caught (%s, %s)"
       % (jobs, label.get("status"), label.get("how")))
    ok(idle.get("status") == "survived", "%d job(s): the break no test checks is still a finding (%s)" % (jobs, idle.get("status")))
    ok(r.get("exit") == 1, "%d job(s): exit 1" % jobs)
print("IMPORT BREAK CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
