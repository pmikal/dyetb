"""Compare dyetb check on progress_case with expected.json (D-050 item 5). Usage: REPORT EXPECTED"""
import json
import sys

r, e = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
fr = r["files"][e["file"]]
filt = {str(k): v for k, v in fr.get("filtered", {}).items()}
st = {b["line"]: b["status"] for b in r["breaks"] if b["file"] == e["file"]}
shown = sorted(x["line"] for x in r["findings"] if x["file"] == e["file"])
rows = [("filtered %s" % ln, filt.get(ln), why) for ln, why in e["filtered"].items()]
rows += [("not filtered %d" % ln, filt.get(str(ln)), None) for ln in e["not_filtered"]]
rows += [("caught %d" % ln, st.get(ln), "caught") for ln in e["caught"]]
rows += [("findings", shown, e["survivors_shown"])]
for n, a, b in rows:
    print(n, "found", a, "expected", b, "pass" if a == b else "FAIL")
ok = all(a == b for _, a, b in rows)
print("PROGRESS CASE:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
