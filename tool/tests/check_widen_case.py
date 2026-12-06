"""Check the widening case (D-042 item 1): python check_widen_case.py narrow.json full.json expected.json"""
import json
import subprocess
import sys

n, f, e = (json.load(open(p)) for p in sys.argv[1:4])
w = n["widening"]
got = {"narrow_test_files": n["selection"]["narrow_test_files"], "wide_test_files": n["selection"]["wide_test_files"],
       "survivors_before": w["survivors_before"], "survivors_after": w["survivors_after"],
       "lines_no_test_before": w["lines_no_test_before"], "lines_no_test_after": w["lines_no_test_after"],
       "rescued_by": sorted({k for r in w["rescued"] for k in r["caught_by"]}),
       "same_as_full": subprocess.run([sys.executable, __file__.replace("check_widen_case.py", "compare_modes.py"),
                                       sys.argv[1], sys.argv[2]], stdout=subprocess.DEVNULL).returncode == 0}
ok = 0
for k, v in e.items():
    good = got[k] == v
    ok += good
    print("%-22s expected %-45s got %-45s %s" % (k, v, got[k], "pass" if good else "FAIL"))
print("WIDEN CASE: %s (%d of %d)" % ("PASS" if ok == len(e) else "FAIL", ok, len(e)))
