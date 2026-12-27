"""Checks for the configuration case (check_config_case.sh). Usage: check_config_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
ok = True
R = "svc/pricing/rates.py"


def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print("%s  %s%s" % ("ok  " if cond else "FAIL", name, ("  (got %s)" % (got,)) if not cond and got != "" else ""))


rd = lambda f: open(os.path.join(O, f)).read()


def load(run):
    try:
        return json.load(open(os.path.join(O, run + ".json")))
    except (OSError, ValueError):
        return None


for run, where in (("toml", ".dyetb.toml"), ("nofork", ".dyetb.toml"), ("pyproject", "pyproject.toml [tool.dyetb]"),
                   ("external", "pyproject.toml [tool.dyetb]")):
    r = load(run)
    if r is None:
        check("%s: JSON report written" % run, False, rd(run + ".err")[-300:])
        continue
    txt = rd(run + ".txt")
    check("%s: no traceback" % run, "Traceback" not in txt + rd(run + ".err"))
    check("%s: exit 0 or 1 (judged)" % run, int(rd(run + ".exit")) in (0, 1), rd(run + ".exit").strip())
    check("%s: the report names the configuration in its setup line" % run,
          ("Setup from %s: test roots: svc (" % where) in txt and "started in svc" in txt, [l for l in txt.splitlines() if "Setup" in l])
    f = r["files"].get(R, {})
    check("%s: rates.py: no line run only by failing tests (the tests pass with the root's command and folder)" % run,
          not f.get("only_failing_tests"), f.get("only_failing_tests"))
    check("%s: rates.py: no line run by no test" % run, not f.get("unreached"), f.get("unreached"))
    br = [b for b in r.get("breaks", []) if b["file"] == R]
    caught = {b["line"] for b in br if b["status"] == "caught"}
    check("%s: rates.py lines 2 to 5 caught (the --rates option reached the tests)" % run, {2, 3, 4, 5} <= caught, sorted(caught))
    check("%s: rates.py line 9 caught by test_label (it opens data/label.txt from svc/)" % run,
          any(b["line"] == 9 and b["status"] == "caught" and any("test_label" in t for t in b.get("caught_by") or []) for b in br),
          [(b["line"], b["status"], b.get("caught_by")) for b in br if b["line"] == 9])
    ids = {t for b in br for t in b.get("caught_by") or []}
    check("%s: test ids named from the repo root" % run, ids and all(t.startswith("svc/tests/test_rates.py::") for t in ids), sorted(ids))
    check("%s: tools/gen.py is outside the source paths: listed, not checked" % run,
          r.get("outside_source") == ["tools/gen.py"] and "tools/gen.py" not in r["files"]
          and "outside the configured source paths, not checked: tools/gen.py" in txt, r.get("outside_source"))
    nc = r.get("selection_not_collected") or []
    check("%s: bench/test_speed.py (under no root) listed with the reason, not blocking" % run,
          [(x["file"], x["kind"]) for x in nc] == [("bench/test_speed.py", "roots")] and "under none of the configured test roots" in txt
          and not r.get("not_judged_uncollected", {}).get("lines"), nc)
    check("%s: bench/test_speed.py never used" % run, not any(t.startswith("bench/") for t in ids))
r = load("none")
if r is None:
    check("none: JSON report written", False)
else:
    txt = rd("none.txt")
    setup = [l for l in txt.splitlines() if "Setup" in l]
    check("none: one setup line says what was detected", len(setup) == 1 and setup[0].startswith(
        "  Setup detected (no dyetb configuration): test roots: the repo root and the subprojects svc, each in a pytest "
        "process of its own; command: python -m pytest, started in the repo root. Source: every .py file outside tests"), setup)
    npc = (r.get("map") or {}).get("not_passing_clean") or []
    check("none: without the configuration svc's tests do not pass on unchanged code (the gap the configuration closes)",
          any(n.startswith("svc/tests/test_rates.py::") for n in npc), npc)
    check("none: tools/gen.py checked (detection counts it as source)", "tools/gen.py" in r["files"])
for run, words in (("bad-key", ["unknown key test_roots", "known: arid_calls, disable_rules, reuse_env, roots, source"]),
                   ("both", ["both .dyetb.toml and [tool.dyetb] in pyproject.toml"]),
                   ("bad-path", ["roots[0].cwd", "is outside"])):
    err = rd(run + ".err")
    check("%s: exit 2" % run, rd(run + ".exit").strip() == "2", rd(run + ".exit").strip())
    check("%s: says why: %s" % (run, words), all(w in err for w in words) and "Traceback" not in err, err.strip()[-300:])
print("CONFIG CASE: %s" % ("PASS" if ok else "FAIL"))
