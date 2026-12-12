"""Compare dyetb check on tool/tests/subproc_helper_case with its expected.json.
Usage: CHECK_JSON EXPECTED"""
import json
import sys

r, e = (json.load(open(p)) for p in sys.argv[1:3])
got = {}
for b in r["breaks"]:
    got.setdefault(str(b["line"]), []).append(b)
rows = []
for ln, want in e["lines"].items():
    bs = got.get(ln, [])
    rows.append(("line %s status" % ln, sorted(set(b["status"] for b in bs)), [want]))
for ln, want in e.get("caught_by", {}).items():
    rows.append(("line %s caught by" % ln, sorted(t for b in got.get(ln, []) for t in b.get("caught_by", [])), want))
rows.append(("findings", [x["line"] for x in r["findings"]], e["findings"]))
rows.append(("check exit", r.get("exit"), e["exit"]))
for n, a, b in rows:
    print(n, "found", a, "expected", b, "pass" if a == b else "FAIL")
ok = all(a == b for _, a, b in rows)
print("SUBPROC HELPER CASE:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
