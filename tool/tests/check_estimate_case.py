"""Checks for check_estimate_case.sh. Usage: check_estimate_case.py OUTDIR"""
import json
import os
import re
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(name):
    with open(os.path.join(O, name)) as fh:
        return json.load(fh)


def lines(name):
    with open(os.path.join(O, name)) as fh:
        return fh.read().splitlines()


cold, err = load("cold.json"), lines("cold.err")
idx = lambda pat: next((i for i, l in enumerate(err) if re.search(pat, l)), None)
i_coll, i_est, i_map = idx(r"collecting: done"), idx(r"warm-up estimate \(an estimate, before any test has run\)"), idx(r"\] coverage map: \d+ test files")
ok(None not in (i_coll, i_est, i_map) and i_coll < i_est < i_map,
   "cold estimate printed after collection, before the map starts (lines %s, %s, %s)" % (i_coll, i_est, i_map))
rng = idx(r"if a test takes 0\.1 s: about .+; if it takes 1\.0 s: about")
ok(rng is not None, "range over assumed test times: %s" % (err[rng].strip() if rng is not None else None))
slow = idx(r"expected slowest \(most tests\): tests/test_f10\.py \(10 tests\), tests/test_f9\.py")
ok(slow is not None, "expected slowest files: the most tests first")
we = cold.get("warm_estimate") or {}
ok(we.get("tests") == 55 and we.get("test_files") == 10 and len(we.get("range_s") or []) == 2, "report: warm_estimate %s"
   % {k: we.get(k) for k in ("tests", "test_files", "range_s", "jobs")})
i_meas = idx(r"warm-up estimate \(an estimate, measured on the first (batch|\d+ batches)")
i_mapend = idx(r"coverage map: done in")
ok(i_meas is not None and i_mapend is not None and i_meas < i_mapend, "measured estimate printed during the map")
m = re.search(r"a cold warm-up takes about (\d+) s", err[i_meas]) if i_meas is not None else None
actual = cold["timing"]["total_s"]
ok(m is not None and 0.5 * actual <= int(m.group(1)) <= 2 * actual,
   "measured estimate %s s against %.0f s actual (within 0.5x to 2x)" % (m.group(1) if m else None, actual))
ok(cold["warm"]["complete"], "cold warm-up complete")
cut, res = load("cut.json"), load("resumed.json")
ok(open(os.path.join(O, "cut.exit")).read().strip() == "3", "the 4 s warm-up is cut by its budget")
rerr = lines("resumed.err")
k = next((l for l in rerr if "have a measured time from an earlier warm-up" in l), None)
ok(k is not None and (res.get("warm_estimate") or {}).get("known_files", 0) > 0,
   "the next warm-up uses the times measured before: %s" % (k.strip() if k else None))
sl = next((l for l in rerr if "expected slowest (measured, else tests x the measured time per test)" in l), "")
ok(re.search(r"slowest .*: tests/test_f10\.py .*tests/test_f9\.py .*tests/test_f8\.py", sl) is not None,
   "its slowest list says what it is based on, measured and estimated files in one order: %s" % sl.strip()[:200])
ok(any("from the times measured before" in l for l in rerr), "and an estimate from the times measured before")
ok(res["warm"]["complete"], "resumed warm-up complete")
print("ESTIMATE CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
