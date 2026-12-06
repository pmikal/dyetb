"""D-042 item 6: compare a narrow-with-widening report with a full-mode report of the same code.
Usage: python compare_modes.py narrow.json full.json  -> prints a diff; exit 0 if verdicts are equal."""
import json
import sys


def verdicts(path):
    r = json.load(open(path))
    if r.get("setup_unfinished"):
        return None, r
    f = {(x["file"], x["line"], x["id"], x["status"]) for x in r.get("findings", [])}
    b = {(x["file"], x["line"], x["id"]): x["status"] for x in r.get("breaks", [])}
    neg = {}
    for rel, fr in r.get("files", {}).items():
        for k in ("unreached", "import_only", "only_set_aside_tests"):
            for ln in fr.get(k, []):
                neg[(rel, ln)] = k
    return {"findings": f, "breaks": b, "neg": neg, "set_aside": set(r.get("set_aside", {}))}, r


a, ra = verdicts(sys.argv[1])
b, rb = verdicts(sys.argv[2])
if a is None or b is None:
    print("UNFINISHED: a report did not finish setup")
    sys.exit(2)
same = True
for k in ("findings", "neg", "set_aside"):
    x, y = a[k], b[k]
    if isinstance(x, dict):
        x, y = set(x.items()), set(y.items())
    if x != y:
        same = False
        print("%s differ:\n  only narrow: %s\n  only full:   %s" % (k, sorted(x - y), sorted(y - x)))
common = set(a["breaks"]) & set(b["breaks"])
diff = sorted(k for k in common if a["breaks"][k] != b["breaks"][k])
if diff:
    same = False
    print("break verdicts differ:", [(k, a["breaks"][k], b["breaks"][k]) for k in diff])
w = ra.get("widening", {})
print("narrow: %s test files of %s; widening survivors %s -> %s, lines no test runs %s -> %s, complete %s; "
      "breaks narrow %d, full %d, in both %d"
      % (ra.get("selection", {}).get("narrow_test_files"), ra.get("selection", {}).get("wide_test_files"),
         w.get("survivors_before"), w.get("survivors_after"), w.get("lines_no_test_before"), w.get("lines_no_test_after"),
         w.get("complete"), len(a["breaks"]), len(b["breaks"]), len(common)))
print("SAME" if same else "DIFFERENT")
sys.exit(0 if same else 1)
