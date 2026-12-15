"""Checks for check_survival_case.sh. Usage: check_survival_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(n):
    with open(os.path.join(O, n + ".json")) as fh:
        return json.load(fh)


w0, w1, w2, w3 = (load("w%d" % i) for i in range(4))
for w in (w0, w1, w2, w3):      # files_mapped counts the files taken from the cache too
    w["map"]["mapped_now"] = w["map"]["files_mapped"] - w["map"]["from_cache"]
ok(w0["map"]["mapped_now"] == 3 and w0["map"]["from_cache"] == 0, "warm-up maps the 3 test files")
ok(w1["map"]["from_cache"] == 3 and w1["map"]["mapped_now"] == 0,
   "an unrelated module in the shared package: all 3 entries survive (%d from the cache)" % w1["map"]["from_cache"])
ok(w2["map"]["from_cache"] == 3 and w2["map"]["mapped_now"] == 0,
   "a helper in the shared tests folder: all 3 entries survive (%d)" % w2["map"]["from_cache"])
ok(w3["map"]["from_cache"] == 2 and w3["map"]["mapped_now"] == 1,
   "a new module beta imports: only test_beta.py is mapped again (%d from the cache, %d mapped)"
   % (w3["map"]["from_cache"], w3["map"]["mapped_now"]))
cw, cc = load("c3-warm"), load("c3-cold")


def verdicts(r):
    return sorted((b["file"], b["line"], b["description"], b["status"]) for b in r["breaks"])


ok(verdicts(cw) == verdicts(cc) and cw["files"] == cc["files"], "the cached check of step 3 matches a check with no cache")
print("SURVIVAL CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
