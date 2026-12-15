"""Compare what two dyetb caches hold, without timings: the cross-commit map entries (one per test
file), the lines run at import, and the screening entries. Prints EQUAL or the first differences.
--effective: per map entry, compare only the tests, their outcomes and the lines each runs, leaving
out which modules its collection imported first (that depends on how test files were batched).
Usage: python compare_maps.py [--effective] CACHE_A CACHE_B"""
import json
import os
import sys


EFFECTIVE = "--effective" in sys.argv
ARGS = [a for a in sys.argv[1:] if a != "--effective"]


def load(root):
    out = {}
    for dirpath, _, files in os.walk(os.path.join(root, "xc")):
        for f in files:
            if not f.endswith(".json"):
                continue
            p = os.path.join(dirpath, f)
            with open(p) as fh:
                v = json.load(fh)
            kind = os.path.relpath(p, root).split(os.sep)[2]
            if kind == "colx":      # the collection index: bookkeeping, holds the last full collection's time
                continue
            if kind == "map" and EFFECTIVE:
                v = {"clean": {n: t.get("outcome") for n, t in v["clean"].items()}, "lines": v["lines"]}
            elif kind == "map":
                v = {"clean": {n: t.get("outcome") for n, t in v["clean"].items()}, "lines": v["lines"],
                     "collect": v.get("collect"), "measured": v.get("measured"),
                     "modules": {k: m for k, m in v.get("modules", {}).items() if m and m.startswith("@dyetb-copy@")}}
            out[os.path.relpath(p, root)] = v
    return out


a, b = load(ARGS[0]), load(ARGS[1])
diff = sorted(set(a) ^ set(b)) + sorted(k for k in set(a) & set(b) if a[k] != b[k])
kinds = {}
for k in a:
    kinds[k.split(os.sep)[2]] = kinds.get(k.split(os.sep)[2], 0) + 1
print("entries: %s" % ", ".join("%s %d" % kv for kv in sorted(kinds.items())))
if not diff:
    print("EQUAL")
else:
    print("DIFFERENT: %d entries" % len(diff))
    for k in diff[:10]:
        print("  ", k, "only in A" if k not in b else "only in B" if k not in a else "")
    sys.exit(1)
