"""Checks for check_warm_truth_case.sh. Usage: check_warm_truth_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


w = json.load(open(os.path.join(O, "warm.json")))
st = json.load(open(os.path.join(O, "status.json")))
wt = open(os.path.join(O, "warm.txt")).read()
stt = open(os.path.join(O, "status.txt")).read()
ok(st["map"] == {"test_files": 3, "mapped": 2} and st["complete"] is False, "cache-status: 2 of 3 test files mapped, not complete")
ok("complete" not in wt.split("The warm-up")[-1].split(".")[0] or "not complete" in wt,
   "the warm-up does not say it is complete")
ok("2 of 3 test files (66%) have a map entry" in wt and "tests/test_gamma.py (no test of it ran" in wt,
   "the warm-up gives the same count, and names the file and why: %s" % [ln for ln in wt.splitlines() if "map entry" in ln][:1])
ok(w["warm"]["complete"] is False and w["warm"]["test_files_mapped"] == 2 and "tests/test_gamma.py" in w["warm"]["no_entry"],
   "the warm-up's JSON: not complete, 2 mapped, the file listed")
ok("Not mapped:       1 test files ran in the warm-up's map but have no entry: tests/test_gamma.py" in stt,
   "cache-status names the file too")
print("WARM TRUTH CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
