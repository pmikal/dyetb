"""Check dyetb check on tool/tests/fork_case: plain pytest passes, the fork server is used with
svc_worker preloaded, and dyetb check exits 0 with nothing set aside and every break caught.
Usage: check_fork_case.py OUTDIR EXPECTED"""
import json
import os
import re
import sys

out, exp = sys.argv[1], json.load(open(sys.argv[2]))
r = json.load(open(os.path.join(out, "check.json")))
reasons = []

m = re.search(r"check exit (\d+)", open(os.path.join(out, "exits.txt")).read())
proc_exit = int(m.group(1)) if m else None
if proc_exit != exp["exit"]:
    reasons.append("process exit %s, expected %s" % (proc_exit, exp["exit"]))
if r.get("exit") != exp["exit"]:
    reasons.append("json exit %s, expected %s" % (r.get("exit"), exp["exit"]))

set_aside = sorted(list(r.get("set_aside") or []))
if set_aside != sorted(exp["set_aside"]):
    reasons.append("set aside %s" % set_aside)

breaks = r.get("breaks") or []
if not breaks:
    reasons.append("no breaks in report")
for b in breaks:
    print("%s:%s %s caught_by=%s" % (b["file"], b["line"], b["status"], b.get("caught_by") or []))
    if exp["every_break"] == "caught" and b["status"] != "caught":
        reasons.append("%s:%s is %s, not caught" % (b["file"], b["line"], b["status"]))

fs = r.get("fork_server") or {}
print("fork_server", json.dumps(fs, sort_keys=True))
if not fs.get("used"):
    reasons.append("fork server not used: %s" % fs.get("why", "?"))
elif fs.get("preloaded", 0) <= 0:
    reasons.append("fork server preloaded nothing")

plain = open(os.path.join(out, "plain.txt")).read()
summary = re.findall(r"^.*\b\d+ (?:passed|failed|error).*$", plain, re.M)
print("plain:", summary[-1] if summary else "(no summary)", "|", (re.findall(r"plain exit \d+", plain) or ["?"])[-1])
if not re.search(r"plain exit 0", plain) or not summary or re.search(r"\d+ (failed|error)", summary[-1]):
    reasons.append("plain pytest run did not pass")

if reasons:
    print("FORK CASE: FAIL (%s)" % "; ".join(reasons))
    sys.exit(1)
print("FORK CASE: PASS")
sys.exit(0)
