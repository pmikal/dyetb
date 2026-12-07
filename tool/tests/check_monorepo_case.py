"""Checks for the monorepo case: subproject configs and shared code. Usage: check_monorepo_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
ok = True
ok3 = True


def check3(name, cond, got=""):
    global ok3
    ok3 &= bool(cond)
    print("%s  shared code: %s%s" % ("ok  " if cond else "FAIL", name, ("  (got %s)" % (got,)) if not cond and got != "" else ""))



def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print("%s  %s%s" % ("ok  " if cond else "FAIL", name, ("  (got %s)" % got) if not cond and got != "" else ""))


rd = lambda f: open(os.path.join(O, f)).read()
ex = lambda f: int(rd(f + ".exit").strip())
for run, prefix in (("root", "svc_a/"), ("sub", "")):
    txt = rd(run + ".txt")
    check("%s: no traceback" % run, "Traceback" not in txt)
    try:
        r = json.load(open(os.path.join(O, run + ".json")))
    except (OSError, ValueError):
        check("%s: JSON report written" % run, False)
        continue
    check("%s: exit code 1 if findings, else 0" % run, ex(run) == (1 if r.get("findings") else 0), ex(run))
    check("%s: no test set aside" % run, not r.get("set_aside"), sorted(r.get("set_aside") or {}))
    files = sorted(r.get("files", {}))
    check("%s: files named from the folder given" % run,
          files == [prefix + "billing/models.py", prefix + "billing/rates.py", prefix + "billing/registry.py"], files)
    judged = [b for b in r.get("breaks", []) if b["status"] in ("caught", "survived", "unstable")]
    check("%s: every reached changed line was broken and judged" % run, len(judged) == 5, len(judged))
    caught = {(b["file"], b["line"]) for b in judged if b["status"] == "caught"}
    check("%s: rates.py line 8 caught by test_tax_negative" % run, (prefix + "billing/rates.py", 8) in caught)
    check("%s: ids are repo-relative test ids" % run,
          all(t.startswith(prefix + "tests/") for b in judged for t in b.get("results", {})))
    # shared code is credited to every test it serves
    by = {(b["file"], b["line"]): b for b in judged}
    m8, r4 = by.get((prefix + "billing/models.py", 8)), by.get((prefix + "billing/registry.py", 4))
    # a line a test runs is judged by the tests of every file whose import at collection runs it too
    # (here: imported inside one test, and at the top of another file)
    check3("%s: models.py line 8 (class body; imported inside test_lazy, at collection by test_models) caught by test_invoice" % run,
           m8 is not None and m8["status"] == "caught" and any(t.endswith("test_models.py::test_invoice") for t in m8["caught_by"]),
           m8 and (m8["status"], m8["caught_by"] or list(m8.get("results", {}))))
    check3("%s: registry.py line 4 (run in a session fixture) caught by test_b_lookup" % run,
           r4 is not None and r4["status"] == "caught" and any(t.endswith("test_registry.py::test_b_lookup") for t in r4["caught_by"]),
           r4 and (r4["status"], r4["caught_by"]))
check("root: subprojects named in the report's one setup line",
      "Setup detected (no dyetb configuration): test roots: the repo root and the subprojects svc_a, svc_b, svc_c, svc_d, "
      "each in a pytest process of its own" in rd("root.txt"))
try:
    k = json.load(open(os.path.join(O, "keep.json")))
    check("keep with --path svc_a and a path from it: kept", k.get("verdict") == "kept", k.get("verdict"))
except (OSError, ValueError):
    check("keep with --path svc_a: JSON report written", False)
a = rd("audit-root.txt")
check("audit at the root: exit 2 naming the fix", ex("audit-root") == 2 and "dyetb audit svc_a" in a, ex("audit-root"))
print("MONOREPO CASE (subproject configs): %s" % ("PASS" if ok else "FAIL"))
print("MONOREPO CASE (shared code): %s" % ("PASS" if ok3 else "FAIL"))
