"""Explain verdict differences between two regression runs (D-074). For each report that differs:
the exit code, and every break whose status differs, flagged KNOWN if it is one of p3's five lines
that vary between runs of the same tool (D-072 item 7). Usage: PRE_DIR POST_DIR"""
import json, os, sys
_src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "compare_verdicts.py")).read()
exec(_src.split("pre, post = sys.argv")[0])     # verdicts() and key(), without running its main part

P3_KNOWN = {("store.py", 52), ("store.py", 59), ("store.py", 101), ("worker.py", 18), ("worker.py", 20)}
pre, post = sys.argv[1], sys.argv[2]
unexplained = 0
for d, _, names in sorted(os.walk(pre)):
    for f in sorted(names):
        if not f.endswith(".json") or "mutants" in d:
            continue
        a = os.path.join(d, f); rel = os.path.relpath(a, pre); b = os.path.join(post, rel)
        if not os.path.exists(b):
            continue
        ra, rb = json.load(open(a)), json.load(open(b))
        va, vb = verdicts(ra), verdicts(rb)
        if va == vb:
            continue
        print("==", rel)
        for k in sorted(set(va) | set(vb)):
            if k in ("breaks", "findings"):
                continue
            if va.get(k) != vb.get(k):
                print("   %s: %r -> %r" % (k, va.get(k), vb.get(k)))
                if not (k == "exit" and va.get(k) is None):
                    unexplained += 1
        sa = dict(va.get("breaks", [])); sb = dict(vb.get("breaks", []))
        for kk in sorted(set(sa) | set(sb), key=str):
            if sa.get(kk) != sb.get(kk):
                known = os.path.basename(kk[0] or "") in {x for x, _ in P3_KNOWN} and (os.path.basename(kk[0]), kk[1]) in P3_KNOWN and "p3" in rel
                print("   %s %s:%s %s: %s -> %s" % ("KNOWN" if known else "NEW  ", kk[0], kk[1], kk[3], sa.get(kk), sb.get(kk)))
                unexplained += 0 if known else 1
print("UNEXPLAINED DIFFERENCES: %d" % unexplained)
