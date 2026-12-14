"""Checks for check_parallel_case.sh. Usage: check_parallel_case.py OUTDIR"""
import json
import os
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


def verdicts(r):
    return sorted((b["file"], b["line"], b["col"], b["operator"], b["description"], b["status"]) for b in r["breaks"])


w1, w4, c1, c4 = load("warm1.json"), load("warm4.json"), load("check1.json"), load("check4.json")
ok(w1["jobs"] == 1 and w4["jobs"] == 4, "jobs recorded: %s and %s" % (w1["jobs"], w4["jobs"]))
ok(w1["warm"]["complete"] and w4["warm"]["complete"], "both warm-ups complete")
ok(w1["map"]["digest"] == w4["map"]["digest"], "warm map digests equal: %s %s" % (w1["map"]["digest"], w4["map"]["digest"]))
cmp = open(os.path.join(O, "compare_maps.txt")).read()
ok("EQUAL" in cmp, "cache entries equal (%s)" % cmp.strip().replace("\n", "; "))
ok(w1["map"]["tests"] == 24 and not w1["map"]["not_passing_clean"] and not w4["map"]["not_passing_clean"],
   "24 tests, every one passed on unchanged code in both (no shared copy): %s/%s %s/%s"
   % (w1["map"]["tests"], w1["map"]["not_passing_clean"], w4["map"]["tests"], w4["map"]["not_passing_clean"]))
err4 = open(os.path.join(O, "warm4.err")).read()
ok("worker processes, each in its own copy of the repo" in err4, "four jobs say so in the progress")
s1, s4 = w1["map"]["wall_s"], w4["map"]["wall_s"]
ok(s4 < s1 * 0.6, "four jobs mapped faster: %.1f s against %.1f s (%.1fx)" % (s4, s1, s1 / s4 if s4 else 0))
ok(c1["map"]["digest"] == c4["map"]["digest"], "check map digests equal")
ok(verdicts(c1) == verdicts(c4) and c1["breaks"], "verdicts equal: %d breaks" % len(c1["breaks"]))
ok(c1["exit"] == c4["exit"] and len(c1["findings"]) == len(c4["findings"]) and c1["findings"],
   "same exit (%s) and findings (%d)" % (c1["exit"], len(c1["findings"])))
cut1, cut2 = load("cut1.json"), load("cut2.json")
e1 = open(os.path.join(O, "cut1.exit")).read().strip()
ok(e1 == "3" and not cut1["warm"]["complete"] and 0 < cut1["warm"]["map"]["mapped"] < 12,
   "four jobs, cut by the budget: exit %s, %s of 12 test files mapped" % (e1, cut1["warm"]["map"]["mapped"]))
ok(cut2["warm"]["complete"] and cut2["map"]["from_cache"] > 0,
   "resumed with four jobs and finished (%d test files from the cut run)" % cut2["map"]["from_cache"])
# a resumed run batches the remaining files anew, so which file's collection first imported a module
# (bookkeeping only) can differ; what the map says to a check must not
ok(cut2["map"]["digest"] == w1["map"]["digest"],
   "cut and resumed map says what one job in one go says: %s %s" % (cut2["map"]["digest"], w1["map"]["digest"]))
print("PARALLEL CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
