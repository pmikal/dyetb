"""Compare two regression-set outputs (regress.sh OUT) run with different settings, such as
DYETB_JOBS=1 and DYETB_JOBS=4: every report with breaks or a map must have the same map digests
and the same verdict for every break. Usage: python compare_regress.py OUT_A OUT_B"""
import json
import os
import sys


def digests(x, path="", out=None):
    out = [] if out is None else out
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "digest" and isinstance(v, str):
                out.append((path, v))
            else:
                digests(v, path + "/" + k, out)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            digests(v, "%s[%d]" % (path, i), out)
    return out


def summary(r):
    br = sorted((b.get("file"), b.get("line"), b.get("col"), b.get("operator"), b.get("description"), b.get("status"))
                for b in r.get("breaks", []) if isinstance(b, dict))
    return {"breaks": br, "digests": sorted(digests(r)), "exit": r.get("exit")}


def reports(root):
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.endswith(".json"):
                p = os.path.join(dirpath, f)
                try:
                    with open(p) as fh:
                        r = json.load(fh)
                except (OSError, ValueError):
                    continue
                if isinstance(r, dict) and ("breaks" in r or "map" in r):
                    out[os.path.relpath(p, root)] = summary(r)
    return out


a, b = reports(sys.argv[1]), reports(sys.argv[2])
same, diff = [], []
for k in sorted(set(a) | set(b)):
    if k not in a or k not in b:
        diff.append((k, "only in one"))
    elif a[k] != b[k]:
        what = [n for n in ("breaks", "digests", "exit") if a[k][n] != b[k][n]]
        diff.append((k, ", ".join(what)))
    else:
        same.append(k)
print("reports compared: %d; equal: %d; different: %d" % (len(same) + len(diff), len(same), len(diff)))
for k, why in diff:
    print("  DIFFERENT %s: %s" % (k, why))
