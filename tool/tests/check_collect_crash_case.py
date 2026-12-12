"""Check the collect crash case: dyetb check must stop with exit 2 and say it could not run.
Usage: check_collect_crash_case.py OUTDIR EXPECTED"""
import json
import os
import sys

out, expected_path = sys.argv[1], sys.argv[2]
e = json.load(open(expected_path))
reasons = []


def read(name):
    try:
        with open(os.path.join(out, name), errors="replace") as fh:
            return fh.read()
    except OSError as err:
        reasons.append("%s missing (%s)" % (name, err))
        return ""


exits = read("exits.txt").strip()
report_txt = read("report.txt")
stderr_txt = read("stderr.txt")
try:
    report = json.load(open(os.path.join(out, "check.json")))
except (OSError, ValueError) as err:
    report = {}
    reasons.append("check.json unreadable (%s)" % err)

if exits != "check exit %d" % e["exit"]:
    reasons.append("process exit is %r, expected 'check exit %d'" % (exits, e["exit"]))
if report.get("exit") != e["exit"]:
    reasons.append("report json exit is %r, expected %d" % (report.get("exit"), e["exit"]))
if e["message_contains"] not in report_txt:
    reasons.append("text report lacks %r" % e["message_contains"])
if any(line.startswith("Traceback") for line in stderr_txt.splitlines()):
    reasons.append("dyetb raised a traceback (see stderr.txt)")

if reasons:
    print("COLLECT CRASH CASE: FAIL (%s)" % "; ".join(reasons))
    sys.exit(1)
print("COLLECT CRASH CASE: PASS")
