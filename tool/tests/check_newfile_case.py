"""The new-file case: with a warm cache, a commit that adds a module gets the same verdicts and the
same lines credited as with no cache. Usage: check_newfile_case.py OUT"""
import json
import os
import sys

O = sys.argv[1]
J = lambda n: json.load(open(os.path.join(O, n + ".json")))
ok = True


def say(cond, msg):
    global ok
    ok &= bool(cond)
    print(("ok    " if cond else "FAIL  ") + msg)


KEYS = ("reached", "import_only", "unreached", "unreached_budget", "nothing_to_break", "only_failing_tests")


def record(r, name):
    f = r["files"].get(name, {})
    return {k: sorted(f.get(k, [])) for k in KEYS}


def unreached(r, name):
    f = record(r, name)
    return f["unreached"] + f["unreached_budget"] + f["import_only"]


def verdicts(r):
    return sorted((x["id"], x["status"]) for x in r["breaks"])


for case, new in (("a", "fixture_app/extra.py"), ("b", "fixture_app/tools/extra_tool.py")):
    w, c = J(case + "-warm"), J(case + "-cold")
    xc = w.get("cross_commit") or {}
    print("info  %s: cross-commit cache use %s" % (case, xc))
    say(verdicts(w) == verdicts(c), "%s: same %d verdicts as with no cache" % (case, len(c["breaks"])))
    say(record(w, new) == record(c, new), "%s: same record for %s: %s" % (case, new, {k: v for k, v in record(c, new).items() if v}))
    say(w["widening"].get("lines_no_test_after") == c["widening"].get("lines_no_test_after")
        if w.get("widening") and c.get("widening") else True, "%s: same count after widening" % case)
    say([x["id"] for x in w["findings"]] == [x["id"] for x in c["findings"]], "%s: same findings (%d)" % (case, len(c["findings"])))
say((J("b-warm").get("cross_commit") or {}).get("screen_hits", 0) + (J("b-warm").get("cross_commit") or {}).get("map_hits", 0) > 0,
    "b: the warm cache was used")
new, lines = "fixture_app/tools/extra_tool.py", (9,)
for case in ("b-cold", "b-warm"):
    say(set(lines) <= set(record(J(case), new)["reached"]), "%s: %s lines %s are run by a test" % (case, new, lines))
print("NEW-FILE CASE: " + ("PASS" if ok else "FAIL"))
