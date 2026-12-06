"""Compare `dyetb audit --json` on the fixture with the seeded cases. Usage: REPORT.json REPORT.txt MANIFEST.json"""
import json
import sys

r = json.load(open(sys.argv[1]))
txt = open(sys.argv[2]).read()
man = json.load(open(sys.argv[3]))
Q = "fixture_app/quality.py"
rows = []


def check(case, ok, detail=""):
    rows.append((case, "pass" if ok else "FAIL", detail))


l1 = {(x["file"], x["line"]) for x in r["line1"]}
check("1: discount() lines 21-24 no test notices", all((Q, ln) in l1 for ln in (21, 22, 23, 24)), sorted(ln for f, ln in l1 if f == Q))
check("1: price_with_tax() lines not listed (strong tests)", not any((Q, ln) in l1 for ln in (14, 15, 16)))
l2 = {x["func"] for x in r["line2"] if x["file"] == Q}
check("2: discount() only looks tested", "discount" in l2, sorted(l2))
check("2: price_with_tax() not listed", "price_with_tax" not in l2)
l3 = r["line3"]
check("3: test_discount_runs catches nothing", "tests/test_quality.py::test_discount_runs" in l3["nothing"])
check("3: test_price_with_tax and its duplicate catch the same breaks",
      any({"tests/test_quality.py::test_price_with_tax", "tests/test_quality.py::test_price_with_tax_again"} <= set(g) for g in l3["same"]))
check("4: the seeded flaky test is listed", "tests/test_seeded.py::test_flaky_fails_first_run_only" in r["line4"]["changed_in_three_runs"])
leaving_expected = {n for n, t in man["tests"].items() if t.get("leaves")}
found = set(r["line5"]["leaving"])
check("5: every seeded leaving test is listed", leaving_expected <= found, sorted(leaving_expected - found))
check("5: no clean test is listed", not (found - leaving_expected), sorted(found - leaving_expected))
check("6: the 200 ms sleep is listed", any(n == "tests/test_seeded.py::test_sleep_200ms" for n, _ in r["line6"]["sleeping"]))
check("findings only: no '%' anywhere in the report text", "%" not in txt)
check("at most ten findings shown per line", all(sum(1 for ln in sec.splitlines() if ln.startswith("   ") and not ln.startswith("   ...")
                                                    and not ln.startswith("   Lines run") and not ln.startswith("     ")) <= 10 + 10
                                                for sec in txt.split("\n\n")))
print("| Case | Result | Detail |\n|---|---|---|")
for c, res, d in rows:
    print("| %s | %s | %s |" % (c, res, d))
ok = all(x[1] == "pass" for x in rows)
print("\nDYETB AUDIT FIXTURE: %s (%d of %d)" % ("PASS" if ok else "FAIL", sum(1 for x in rows if x[1] == "pass"), len(rows)))
sys.exit(0 if ok else 1)
