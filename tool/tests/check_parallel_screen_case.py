"""Checks for check_parallel_screen_case.sh. Usage: check_parallel_screen_case.py OUTDIR"""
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


w1, w3, c1, c3 = load("warm1"), load("warm3"), load("check1"), load("check3")
s1, s3 = w1["warm"]["screening"], w3["warm"]["screening"]
ok(s1.get("runs_done") == 3 and s3.get("runs_done") == 3, "both warm-ups finish the 3 screening runs")
ok("parallel" not in s1 and s3.get("parallel") == 3, "one worker screens one run at a time, three run all three at once (%s)" % s3.get("parallel"))
ok(w1["warm"]["set_aside"] == w3["warm"]["set_aside"] == 1, "the flaky test is set aside with either (%s, %s)"
   % (w1["warm"]["set_aside"], w3["warm"]["set_aside"]))
t1, t3 = w1["timing"]["screening_s"], w3["timing"]["screening_s"]
ok(t3 < 0.6 * t1, "screening with three workers takes under 60%% of one worker's time (%.1f s against %.1f s)" % (t3, t1))


def verdicts(r):
    return sorted((b["file"], b["line"], b["description"], b["status"]) for b in r["breaks"])


ok(verdicts(c1) == verdicts(c3) and c1["files"] == c3["files"], "check --all: the same verdicts with one worker and three")
ok(sorted(c1.get("set_aside", {})) == sorted(c3.get("set_aside", {})) == ["tests/test_flaky.py::test_third_run_fails"],
   "check --all: the same test set aside (%s)" % sorted(c3.get("set_aside", {})))
print("PARALLEL SCREEN CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
