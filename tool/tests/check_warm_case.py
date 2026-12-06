"""D-076: the warm cache is used and changes no verdict. Usage: warm.json warmcheck.json cold.json"""
import json
import sys

w, h, c = (json.load(open(p)) for p in sys.argv[1:4])
ok = True


def say(cond, msg):
    global ok
    ok &= bool(cond)
    print(("ok    " if cond else "FAIL  ") + msg)


say(w["exit"] == 0 and w.get("warm", {}).get("tests_mapped", 0) > 0, "warm: exit 0, tests mapped (%s)" % w.get("warm"))
say(not w.get("breaks"), "warm: no break tried")
v = lambda r: sorted((x["id"], x["status"]) for x in r["breaks"])
say(v(h) == v(c), "check with the warm cache: same %d verdicts as with no cache" % len(c["breaks"]))
say([x["id"] for x in h["findings"]] == [x["id"] for x in c["findings"]], "same findings (%d)" % len(c["findings"]))
say(h["exit"] == c["exit"], "same exit (%s)" % c["exit"])
xc = h.get("cross_commit") or {}
print("info  cross-commit cache use: %s (test files that ran the changed file are mapped again by design)" % xc)
say(h.get("screened_from_cross_commit", 0) > 0, "screening from the warm cache: %s of %s" % (h.get("screened_from_cross_commit"), h.get("screened_tests")))
print("info  " + "wall: warm %.1fs, cold %.1fs (measured, one run)" % (h["timing"]["total_s"], c["timing"]["total_s"]))
print("WARM CASE: " + ("PASS" if ok else "FAIL"))
