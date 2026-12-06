"""Compare dyetb check and keep on tool/tests/order_case with its expected.json (D-075 item 2).
Usage: CHECK_JSON KEEP_JSON EXPECTED"""
import json
import sys

r, k, e = (json.load(open(p)) for p in sys.argv[1:4])
st = {str(b["line"]): b for b in r["breaks"]}
rows = []
for ln, want in e["lines"].items():
    rows.append(("line %s status" % ln, (st.get(ln) or {}).get("status"), want))
for ln, want in e["unreliable_tests"].items():
    rows.append(("line %s unreliable tests" % ln, (st.get(ln) or {}).get("unreliable_tests"), want))
for ln, want in e["aside_cap"].items():
    rows.append(("line %s cap" % ln, (st.get(ln) or {}).get("aside_cap"), want))
rows.append(("findings", [x["line"] for x in r["findings"]], e["findings"]))
rows.append(("no unreliable line among findings",
             not ({x["line"] for x in r["findings"]} & {x["line"] for x in r.get("not_judged_unreliable", [])}), True))
rows.append(("check exit", r.get("exit"), e["exit"]))
rows.append(("keep verdict", k.get("verdict"), e["keep_verdict"]))
rows.append(("keep exit", k.get("exit"), e["keep_exit"]))
for n, a, b in rows:
    print(n, "found", a, "expected", b, "pass" if a == b else "FAIL")
ok = all(a == b for _, a, b in rows)
print("ORDER CASE:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
