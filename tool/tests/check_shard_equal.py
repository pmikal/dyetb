"""Table for check_shard_equal.sh. Usage: check_shard_equal.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]


def load(n, f):
    try:
        with open(os.path.join(O, n, f)) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def text(n, f):
    try:
        with open(os.path.join(O, n, f)) as fh:
            return fh.read()
    except OSError:
        return ""


def verdicts(r):
    return None if r is None else sorted((b["file"], b["line"], b["col"], b["operator"], b["description"], b["status"])
                                         for b in r.get("breaks", []))


def dig(r):
    return None if r is None else (r.get("map") or {}).get("digest")


rows, bad = [], []
for n in sorted(os.listdir(O)):
    if not os.path.isdir(os.path.join(O, n)):
        continue
    ref, ref2, fin = load(n, "ref.json"), load(n, "ref2.json"), load(n, "final.json")
    cr, cm, cr2 = load(n, "check_ref.json"), load(n, "check_merged.json"), load(n, "check_ref2.json")
    self_same = dig(ref) == dig(ref2) and "EQUAL" in text(n, "compare_self.txt") and verdicts(cr) == verdicts(cr2)
    map_same = dig(ref) == dig(fin) and dig(cr) == dig(cm) and "EQUAL" in text(n, "compare.txt")
    v_same = verdicts(cr) == verdicts(cm)
    shards = [load(n, "shard%d.json" % k) for k in (1, 2, 3)]
    sizes = [((s or {}).get("shard") or {}).get("test_files") for s in shards]
    warm_state = "complete" if ref and (ref.get("warm") or {}).get("complete") else "exit %s" % (ref or {}).get("exit")
    ok = (map_same and v_same) or not self_same
    if not ok:
        bad.append(n)
    rows.append("%-20s %-10s shards %-12s map %-5s verdicts %-5s (%s breaks)%s" % (
        n, warm_state, sizes, "same" if map_same else "DIFF", "same" if v_same else "DIFF",
        len(verdicts(cr) or []), "" if self_same else "  -- differs between two single runs too (map or verdicts)"))
print("\n".join(rows))
print("SHARD EQUALITY %s%s" % ("PASS" if not bad else "FAIL", "" if not bad else ": " + ", ".join(bad)))
