"""Verdict-level comparison of two regression runs (before and after the rename to dyetb).
For every report: exit code, and for every break (file, line, col, operator, before, after, with the old name
mapped to the new) its status; plus the findings with their labels. Which test is credited first and timings
are not compared: they depend on test order by measured duration. Usage: PRE_DIR POST_DIR"""
import json, os, sys

OLD = "t" + "ft"   # the old name, built so a text rename of the repo cannot rewrite it

def m(s):
    return s.replace(OLD.upper(), "DYETB").replace(OLD.title(), "Dyetb").replace(OLD, "dyetb") if isinstance(s, str) else s

def key(b):
    return (b.get("file"), b.get("line"), b.get("col"), b.get("operator"), m(b.get("before")), m(b.get("after")))

def verdicts(r):
    out = {"exit": r.get("exit")}
    if "breaks" in r and isinstance(r["breaks"], list):
        out["breaks"] = sorted((key(b), b.get("status")) for b in r["breaks"])
    if "findings" in r and isinstance(r["findings"], list):
        out["findings"] = sorted((key(f), f.get("status"), m(f.get("label")) if f.get("label") else None) for f in r["findings"])
    for k in ("verdict", "reason", "unique", "survivors", "agree", "A_agree", "A_compared", "B_agree", "B_dyetb_breaks", "B_" + OLD + "_breaks"):
        if k in r:
            out[m(k)] = json.loads(m(json.dumps(r[k], sort_keys=True)))
    return out

pre, post = sys.argv[1], sys.argv[2]; ok = True; n = 0
for d, _, names in sorted(os.walk(pre)):
    for f in sorted(names):
        if not f.endswith(".json") or "mutants" in d:
            continue
        a = os.path.join(d, f); rel = os.path.relpath(a, pre); b = os.path.join(post, rel)
        if not os.path.exists(b):
            print("MISSING ", rel); ok = False; continue
        va, vb = verdicts(json.load(open(a))), verdicts(json.load(open(b))); n += 1
        same = va == vb; ok &= same
        print("same    " if same else "DIFFERS ", rel)
print("%s (%d reports)" % ("ALL VERDICTS MATCH" if ok else "VERDICT MISMATCH", n))
sys.exit(0 if ok else 1)
