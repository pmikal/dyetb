"""Compare a `dyetb check --json` report on the fixture with tool/tests/fixture/dyetb-manifest.json.
Usage: python check_fixture.py REPORT.json MANIFEST.json  -> prints a table, exit 0 only on PASS."""
import json
import sys

r = json.load(open(sys.argv[1]))
m = json.load(open(sys.argv[2]))
f = m["file"]
fr = r["files"][f]
status = {b["line"]: b["status"] for b in r["breaks"] if b["file"] == f}
shown = {x["line"] for x in r["findings"] if x["file"] == f}
rows, ok = [], True


def check(case, line, expected, found):
    global ok
    good = expected == found
    ok &= good
    rows.append((case, line, expected, found, "pass" if good else "FAIL"))


for ln in m["survivors"]["lines"]:
    check("survivor, shown", ln, "survived+shown", ("%s+%s" % (status.get(ln), "shown" if ln in shown else "hidden")))
for ln in m["caught"]["lines"]:
    check("caught", ln, "caught", status.get(ln))
for ln, rule in m["filtered"]["lines"].items():
    check("filtered", int(ln), rule, fr.get("filtered", {}).get(ln) or fr.get("filtered", {}).get(int(ln)))
for ln in m["unreached"]["lines"]:
    check("unreached", ln, True, ln in fr["unreached"])
for ln in m["import_only"]["lines"]:
    check("import only", ln, True, ln in fr["import_only"])
for ln in m["nothing_to_break"]:
    check("nothing to break", ln, True, ln in fr.get("nothing_to_break", []))
extra = sorted(shown - set(m["survivors"]["lines"]))
check("no other finding", "-", [], extra)
check("exit code", "-", 1, r["exit"])
print("| Case | Line | Expected | Found | Result |\n|---|---|---|---|---|")
for row in rows:
    print("| %s | %s | %s | %s | %s |" % row)
print("\nDYETB CHECK FIXTURE: %s (%d of %d)" % ("PASS" if ok else "FAIL", sum(1 for x in rows if x[4] == "pass"), len(rows)))
sys.exit(0 if ok else 1)
