"""Compare dyetb check on tool/tests/flaky_case with its expected.json. Usage: REPORT EXPECTED"""
import json
import sys

r, e = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
st = {b["line"]: b["status"] for b in r["breaks"]}
rows = [("double", st.get(e["double_line"]), e["double"]), ("triple", st.get(e["triple_line"]), e["triple"]),
        ("quad", st.get(e["quad_line"]), e["quad"]), ("set_aside", sorted(r["set_aside"]), e["set_aside"]),
        ("findings", [x["line"] for x in r["findings"]], e["findings"])]
for n, a, b in rows:
    print(n, "found", a, "expected", b, "pass" if a == b else "FAIL")
ok = all(a == b for _, a, b in rows)
print("FLAKY CASE:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
