"""Check who left a test file out (tool/tests/norecurse_case). Usage: OUTDIR EXPECTED"""
import json
import os
import sys

o, e = sys.argv[1], json.load(open(sys.argv[2]))
reasons = []
for case in ("default", "repo_set"):
    want = e[case]
    r = json.load(open(os.path.join(o, case + ".json")))
    got = [x for x in r.get("selection_not_collected") or [] if x["file"] == want["file"]]
    print("%s: %s" % (case, got))
    if len(got) != 1:
        reasons.append("%s: %s listed %d times, expected once" % (case, want["file"], len(got)))
        continue
    for k in ("kind", "reason"):
        if got[0].get(k) != want[k]:
            reasons.append("%s: %s %r, expected %r" % (case, k, got[0].get(k), want[k]))
    txt = open(os.path.join(o, case + ".txt")).read()
    if want["reason"] not in txt:
        reasons.append("%s: the report text does not give the reason" % case)
if reasons:
    print("NORECURSE CASE: FAIL (%s)" % "; ".join(reasons))
    sys.exit(1)
print("NORECURSE CASE: PASS")
