"""Run `dyetb keep` on every fixture candidate and compare with candidates/expected.json.
Runs inside dyetb-tool:1 in a git copy of the fixture made by fixture_repo.sh. Usage: python check_keep_fixture.py FIXTURE_COPY OUT_DIR"""
import io
import json
import os
import sys
import time

sys.path.insert(0, "/opt/dyetb-tool")
from dyetb.keep import run_keep  # noqa: E402

root, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
exp = json.load(open(os.path.join(root, "candidates", "expected.json")))
rows, ok = [], True
for cand, e in exp.items():
    if cand == "about":
        continue
    buf = io.StringIO()
    t0 = time.perf_counter()
    code = run_keep(root, os.path.join(root, cand), out=buf, json_path=os.path.join(out, os.path.basename(cand) + ".json"))
    wall = time.perf_counter() - t0
    open(os.path.join(out, os.path.basename(cand) + ".txt"), "w").write(buf.getvalue())
    r = json.load(open(os.path.join(out, os.path.basename(cand) + ".json")))
    good = r["verdict"] == e["verdict"] and r["reason"].startswith(e["reason_starts"])
    if e.get("survivors_listed"):
        good = good and bool([x for x in r.get("survivors", []) if not x.get("equivalent")])
    ok &= good
    rows.append((cand, e["verdict"] + ": " + e["reason_starts"], r["verdict"] + ": " + r["reason"],
                 len(r.get("survivors", [])), "%.1f" % wall, "pass" if good else "FAIL"))
print("| Candidate | Expected | Found | Survivors returned | Seconds | Result |\n|---|---|---|---|---|---|")
for row in rows:
    print("| %s | %s | %s | %s | %s | %s |" % row)
print("\nDYETB KEEP FIXTURE: %s (%d of %d)" % ("PASS" if ok else "FAIL", sum(1 for r in rows if r[-1] == "pass"), len(rows)))
sys.exit(0 if ok else 1)
