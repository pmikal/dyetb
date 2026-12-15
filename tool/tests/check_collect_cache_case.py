"""Checks for check_collect_cache_case.sh. Usage: check_collect_cache_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


r0, r1, full, r2 = (json.load(open(os.path.join(O, n + ".json"))) for n in ("r0", "r1", "r1-full", "r2"))
ok((r0.get("collection") or {}).get("mode") == "full", "first run: a full collection (%s)" % r0.get("collection"))
c1 = r1.get("collection") or {}
ok(c1.get("mode") == "per test file" and c1.get("collected_now") == 2 and c1.get("from_cache") == 3,
   "second commit: 2 test files collected now, 3 from the cache (%s)" % c1)
ok(r1["selection_collected_tests"] == full["selection_collected_tests"] == 8,
   "the same 8 tests as a full collection (%s, %s)" % (r1["selection_collected_tests"], full["selection_collected_tests"]))


def verdicts(r):
    return sorted((b["file"], b["line"], b["description"], b["status"]) for b in r["breaks"])


ok(verdicts(r1) == verdicts(full), "the same verdicts as with no cache")
r1b = json.load(open(os.path.join(O, "r1b.json")))
c1b = r1b.get("collection") or {}
ok(c1b.get("mode") == "per test file" and c1b.get("collected_now") == 1 and r1b["selection_collected_tests"] == 8,
   "a changed file outside testpaths is collected again with the repo's configuration, and still left out (%s, %s tests)"
   % (c1b, r1b["selection_collected_tests"]))
nc = {x["file"]: x for x in r2.get("selection_not_collected") or []}
ok("tests/test_gamma.py" in nc and nc["tests/test_gamma.py"]["kind"] == "error",
   "a test file that no longer collects is reported as failing to collect (%s)" % nc.get("tests/test_gamma.py"))
print("COLLECT CACHE CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
