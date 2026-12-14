"""Check the warm progress case. Usage: check_warm_progress_case.py OUTDIR"""
import json
import os
import re
import sys

O = sys.argv[1]


def action_rows():
    """The Action's warm mode: kind budget then warm, the cut summary and the finished one in the
    job log and on the job summary page, and the cache status on both."""
    rows = []
    for leg, kind, says in ((1, "budget", "Finished: coverage map"), (2, "warm", "The warm-up is complete")):
        d = os.path.join(O, "action%d" % leg)
        log, summ, outp = (open(os.path.join(d, f)).read() for f in ("joblog.txt", "summary.md", "output.txt"))
        rows += [("action %d: kind" % leg, "kind=%s" % kind in outp, True),
                 ("action %d: job log has the progress and the summary" % leg,
                  "coverage map:" in log and says in log and "dyetb cache-status:" in log, True),
                 ("action %d: job summary page has the summary and cache status" % leg,
                  "## dyetb warm-up" in summ and says in summ and "Coverage map:" in summ, True)]
    rows.append(("action 2: job summary says it resumed", "Resumed from a partial cache" in
                 open(os.path.join(O, "action2", "summary.md")).read(), True))
    rows.append(("action 2: cache status complete", "Complete:         yes" in
                 open(os.path.join(O, "action2", "summary.md")).read(), True))
    return rows


if sys.argv[2:] == ["action"]:
    rows = action_rows()
    for n, a, b in rows:
        print(n, "found", a, "expected", b, "pass" if a == b else "FAIL")
    ok = all(a == b for _, a, b in rows)
    print("WARM PROGRESS CASE (ACTION):", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


def rd(n):
    with open(os.path.join(O, n)) as fh:
        return fh.read()


ex = {n: int(rd(n + ".exit").strip()) for n in ("warm1", "status1", "warm2", "status2")}
w1, e1, w2, e2 = rd("warm1.txt"), rd("warm1.err"), rd("warm2.txt"), rd("warm2.err")
s1, s2 = json.loads(rd("status1.json")), json.loads(rd("status2.json"))
r1, r2 = json.loads(rd("warm1.json")), json.loads(rd("warm2.json"))
m = re.search(r"coverage map: done in [\d.]+s: (\d+) of 8 test files mapped", e1)
k = int(m.group(1)) if m else None
rows = [
    ("run 1: cut by the budget, exit 3", ex["warm1"], 3),
    ("run 1: collecting starts, with elapsed time", bool(re.search(r"dyetb \[ *[\d.]+s\] collecting", e1)), True),
    ("run 1: collecting ends, with its time", bool(re.search(r"collecting: done in [\d.]+s", e1)), True),
    ("run 1: map progress, test files done of total", bool(re.search(r"coverage map: \d+ of 8 test files done \(\d+%\)", e1)), True),
    ("run 1: map ends with files mapped", k is not None, True),
    ("run 1: some but not all files mapped", k is not None and 0 < k < 8, True),
    ("run 1: says what was finished", "Finished: coverage map %s of 8 test files" % k in w1, True),
    ("run 1: says what remains", "Remaining: coverage map: %s test files" % (8 - (k or 0)) in w1, True),
    ("run 1: estimate, labelled", bool(re.search(r"Estimate of the time still needed: about .+ \(an estimate", w1)), True),
    ("run 1: report marks it unfinished", (r1.get("warm") or {}).get("complete"), False),
    ("status 1: incomplete, exit 3", ex["status1"], 3),
    ("status 1: map count matches run 1", (s1.get("map") or {}).get("mapped"), k),
    ("status 1: screening not started", (s1.get("screening") or {}).get("tests"), None),
    ("status 1: has an age", isinstance(s1.get("age_s"), int), True),
    ("run 2: finishes, exit 0", ex["warm2"], 0),
    ("run 2: says it resumes, with how much was done",
     "resuming from a partial cache: %s of 8 test files" % k in e2, True),
    ("run 2: map progress", bool(re.search(r"coverage map: 8 of 8 test files done \(100%\)", e2)), True),
    ("run 2: screening run k of 3, tests done of total",
     all(re.search(r"screening run %d of 3: \d+ of 8 tests done" % i, e2) for i in (1, 2, 3)), True),
    ("run 2: screening ends, with its time", bool(re.search(r"screening for flaky tests: done in [\d.]+s", e2)), True),
    ("run 2: complete, says it resumed", "The warm-up is complete" in w2 and "Resumed from a partial cache" in w2, True),
    ("status 2: complete, exit 0", ex["status2"], 0),
    ("status 2: map 8 of 8", (s2.get("map") or {}).get("mapped"), 8),
    ("status 2: screening 8 of 8", [(s2.get("screening") or {}).get(x) for x in ("screened", "tests")], [8, 8]),
]
for n, a, b in rows:
    print(n, "found", a, "expected", b, "pass" if a == b else "FAIL")
ok = all(a == b for _, a, b in rows)
print("WARM PROGRESS CASE:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
