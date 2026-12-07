"""Checks for the collection case (check_collection_case.sh). Usage: check_collection_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
ok = True
T = "svc_d/orders/totals.py"


def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print("%s  %s%s" % ("ok  " if cond else "FAIL", name, ("  (got %s)" % (got,)) if not cond and got != "" else ""))


rd = lambda f: open(os.path.join(O, f)).read()
check("pytest 7 used for the second run", rd("pytest7.txt").startswith("pytest 7."), rd("pytest7.txt").strip())
for run in ("default", "pytest7"):
    try:
        r = json.load(open(os.path.join(O, run + ".json")))
    except (OSError, ValueError):
        check("%s: JSON report written" % run, False)
        continue
    txt = rd(run + (".txt.report" if run == "pytest7" else ".txt"))
    check("%s: no traceback" % run, "Traceback" not in txt)
    check("%s: svc_c and svc_d are subprojects of their own" % run,
          {"svc_c", "svc_d"} <= set(r.get("pytest_configurations") or []), r.get("pytest_configurations"))
    check("%s: every test file that imports the changed code was collected" % run,
          not r.get("selection_not_collected"), r.get("selection_not_collected"))
    judged = [b for b in r.get("breaks", []) if b["file"] == T and b["status"] in ("caught", "survived", "unstable")]
    check("%s: totals.py breaks judged" % run, len(judged) >= 3, len(judged))
    by_api = [b for b in judged if any(t.startswith("svc_d/tests/test_api.py::") for t in b.get("caught_by") or [])]
    check("%s: test_api.py (imports its conftest directly) catches totals.py breaks" % run, by_api, [b.get("caught_by") for b in judged])
    f = r["files"].get(T, {})
    check("%s: only items() (line 13, no test yet) reported as run by no test; never line 7 (test_api.py runs it)" % run,
          f.get("unreached") == [13], f.get("unreached"))
    found = [(x["file"], x["line"]) for x in r.get("findings", []) if x["file"] == T]
    check("%s: no false finding at totals.py:9 (the rounding line test_discounted checks)" % run, (T, 9) not in found, found)
try:
    r = json.load(open(os.path.join(O, "optional.json")))
    txt = rd("optional.txt")
    nc = r.get("selection_not_collected") or []
    opt = [x for x in nc if x["file"] == "svc_d/tests/test_optional.py"]
    check("optional: the uncollected test file is listed", len(opt) == 1, nc)
    check("optional: with the collection error as the reason", opt and opt[0]["kind"] == "error"
          and "not_installed_extra" in opt[0]["reason"], opt)
    check("optional: the text report says so", "test_optional.py" in txt and "not_installed_extra" in txt and "not collected" in txt)
    check("optional: no finding in totals.py", not [x for x in r.get("findings", []) if x["file"] == T],
          [(x["file"], x["line"]) for x in r.get("findings", [])])
    f = r["files"].get(T, {})
    check("optional: totals.py has no line \"run by no test\"", not f.get("unreached") and not f.get("unreached_budget"), f)
    nj = (r.get("not_judged_uncollected") or {}).get("files", {})
    check("optional: totals.py is not judged because of test_optional.py", nj.get(T) == ["svc_d/tests/test_optional.py"], nj)
    surv = [b for b in r.get("breaks", []) if b["file"] == T and b["status"] in ("survived", "unstable")]
    check("optional: no totals.py break left as survived", not surv, surv)
    check("optional: items() (line 13, tested only by the uncollected file) is not judged",
          13 in f.get("not_judged_uncollected", []), f.get("not_judged_uncollected"))
    check("optional: the text report lists it as not judged", "Not judged: a test file that imports this code failed to collect" in txt)
    check("optional: exit 4 (not a pass)", int(rd("optional.exit")) == 4, rd("optional.exit").strip())
except (OSError, ValueError) as e:
    check("optional: JSON report written", False, e)
# the wider check tries test files named after a changed module first, then by import distance
try:
    from dyetb.check import _name_matcher
    named = _name_matcher(["svc_d/orders/totals.py", "pkg/sub/__init__.py"])
    yes = ["svc_d/tests/test_totals.py", "t/test_totals_api.py", "t/totals_test.py", "t/test_sub.py"]
    no = ["svc_d/tests/test_api.py", "t/test_subtotals.py", "t/test_e2e.py"]
    check("named first: %s match, %s do not" % (yes, no), all(named(f) for f in yes) and not any(named(f) for f in no),
          [f for f in yes if not named(f)] + [f for f in no if named(f)])
    dist = {"t/test_api.py": 1, "t/test_totals_api.py": 2, "t/test_e2e.py": 1}
    order = sorted(dist, key=lambda f: (not named(f), dist[f], f))
    check("wider order: the named file first, then by import distance", order == ["t/test_totals_api.py", "t/test_api.py", "t/test_e2e.py"], order)
except ImportError as e:
    check("name matcher importable", False, e)
print("COLLECTION CASE: %s" % ("PASS" if ok else "FAIL"))
