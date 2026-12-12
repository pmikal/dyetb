"""Compare dyetb check's breaks in flakypkg (tool/tests/subproc_flaky_case) with expected.json.
Usage: CHECK_JSON EXPECTED"""
import json
import sys

r, e = (json.load(open(p)) for p in sys.argv[1:3])


def short(f):
    return f.split("flakypkg/", 1)[-1] if "flakypkg/" in f else f


pkg = [b for b in r["breaks"] if "flakypkg/" in b["file"]]
for b in sorted(pkg, key=lambda b: (b["file"], b["line"])):
    print("%s:%s %s %s" % (short(b["file"]), b["line"], b["status"], b.get("caught_by") or []))

reasons = []
for want in e["breaks"]:
    got = [b for b in pkg if short(b["file"]) == want["file"] and b["line"] == want["line"]]
    statuses = sorted(set(b["status"] for b in got))
    if statuses != [want["status"]]:
        reasons.append("%s:%s status %s, expected %s" % (want["file"], want["line"], statuses, want["status"]))
    if "caught_by" in want:
        by = sorted(t for b in got for t in b.get("caught_by", []))
        if not any(t.endswith(x) for t in by for x in want["caught_by"]):
            reasons.append("%s:%s caught_by %s, expected %s" % (want["file"], want["line"], by, want["caught_by"]))

finding_keys = {(short(x["file"]), x["line"]) for x in r.get("findings", [])}
for want in e["breaks"]:
    if want["status"] == "unstable" and (want["file"], want["line"]) not in finding_keys:
        reasons.append("%s:%s unstable but not among findings" % (want["file"], want["line"]))

for b in pkg:
    if b["status"] == "survived":
        reasons.append("%s:%s survived" % (short(b["file"]), b["line"]))

if reasons:
    print("SUBPROC FLAKY CASE: FAIL (%s)" % "; ".join(reasons))
    sys.exit(1)
print("SUBPROC FLAKY CASE: PASS")
sys.exit(0)
