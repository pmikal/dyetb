"""Checks for check_map_share_case.sh. Usage: check_map_share_case.py OUTDIR"""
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


def status(r, file, func):
    return sorted({b["status"] for b in r.get("breaks", []) if b["file"] == file and b.get("func") == func})


s, f = load("short"), load("full")
mi = s.get("map_incomplete") or {}
ok(mi.get("files") == ["tests/test_zslow.py"] and mi.get("stopped_by") == "share",
   "default share: the map stops at 40%% of the budget with tests/test_zslow.py unmapped (%s)" % mi)
ok(s["timing"]["coverage_map_s"] <= 0.4 * 60 + 3, "the map took at most 40%% of the 60 s budget (%.1f s)" % s["timing"]["coverage_map_s"])
ok(status(s, "app/core.py", "double") == ["caught"], "double() is still judged with the partial map: caught (%s)" % status(s, "app/core.py", "double"))
core = s["files"]["app/core.py"]
nj = set(core.get("not_judged_map", []))
ok(10 in nj and 6 not in nj, "triple() (run by no mapped test) is not judged: map incomplete; half() is not (%s)" % sorted(nj))
ok(not core.get("unreached") and not core.get("unreached_budget"), "triple() is not reported as run by no test (%s, %s)"
   % (core.get("unreached"), core.get("unreached_budget")))
fs = {(x["file"], x["line"]): x for x in s.get("findings", [])}
h = fs.get(("app/core.py", 6)) or {}
ok(h.get("certain") is False and h.get("map_percent") == 66 and h.get("unmapped_test_files") == 1
   and "2 of 3 test files" in h.get("checked_against", "") and "1 test file that imports this code was not mapped" in h.get("checked_against", ""),
   "half(): mapped tests run it and did not notice, so a finding labelled not certain, 66%%, 1 unmapped importer (%s)"
   % {k: h.get(k) for k in ("certain", "map_percent", "unmapped_test_files", "checked_against")})
o = fs.get(("app/other.py", 2)) or {}
ok(o.get("certain") is True and not o.get("checked_against"), "app/other.py, which only mapped test files import, has a certain finding")
ok(set(fs) == {("app/core.py", 6), ("app/other.py", 2)}, "exactly those two findings (%s)" % sorted(fs))
ok(s.get("findings_count") == {"certain": 1, "not_certain": 1}, "findings_count: 1 certain, 1 not certain (%s)" % s.get("findings_count"))
ok(s.get("not_judged_map", {}).get("lines") == 1 and s["exit"] == 1, "not_judged_map in the JSON (1 line), exit 1 (%s, exit %s)"
   % (s.get("not_judged_map", {}).get("lines"), s["exit"]))
txt = open(os.path.join(O, "short.txt")).read()
ok("not judged: map incomplete" in txt and "--map-share" in txt and "Not certain: checked against" in txt
   and "1 certain, 1 not certain" in txt, "the report says which lines are not judged, which finding is not certain, and why")
ok(not f.get("map_incomplete") and not f.get("not_judged_map"), "--map-share 100: the map is complete (%s)" % f.get("map_incomplete"))
ok(status(f, "app/core.py", "half") == ["caught"] and status(f, "app/core.py", "triple") == ["caught"],
   "--map-share 100: test_zslow.py catches half() and triple() (%s, %s)" % (status(f, "app/core.py", "half"), status(f, "app/core.py", "triple")))
print("MAP SHARE CASE " + ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
