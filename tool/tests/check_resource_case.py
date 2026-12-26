"""Checks for check_resource_case.sh. Usage: check_resource_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(n):
    try:
        with open(os.path.join(O, n + ".json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def read(n):
    try:
        with open(os.path.join(O, n)) as fh:
            return fh.read().strip()
    except OSError:
        return ""


def not_finished(name, reason, what, label):
    r, txt = load(name), read(name + ".txt")
    nf = r.get("not_finished") or {}
    ok(read(name + ".exit") == "3" and r.get("exit") == 3, "%s: exit 3 (%s, JSON %s)" % (label, read(name + ".exit"), r.get("exit")))
    ok(nf.get("reason") == reason and nf.get("phase") and nf.get("detail"),
       "%s: the JSON says not finished, %s, with the phase and the detail (%s)" % (label, reason, nf))
    res = r.get("resources") or {}
    ok(res.get("dyetb_peak_memory_mb") and res.get("disk") and (r.get("timing") or {}).get("total_s") is not None,
       "%s: the JSON has memory, disk and time figures" % label)
    ok(("not finished: %s" % what) in txt and " during " in txt and "Memory: dyetb's peak" in txt and "Time so far:" in txt,
       "%s: the text report says so, with the figures" % label)
    ok("Traceback" not in txt and "internal error" not in txt, "%s: no traceback, no internal error" % label)
    return r, txt


p = load("plain")
ok(read("plain.exit") in ("0", "1") and p.get("exit") in (0, 1) and "not_finished" not in p,
   "an ordinary check is unchanged (exit %s, no not_finished in the JSON)" % read("plain.exit"))

r, txt = not_finished("floor", "disk", "the disk ran out of space", "free space below the floor")
ok("DYETB_MIN_FREE_MB" in txt, "free space below the floor: the report names the setting")

r, txt = not_finished("full", "disk", "the disk ran out of space", "a full disk (warm-up)")
ok(read("full.left") == "" and int(read("full.kb") or 0) < 2000,
   "a full disk (warm-up): the copy of the repo is removed, the logs stay (%s KB of dyetb's left on the 24 MB disk)" % read("full.kb"))
ok("No break was tried; this is not a check." in txt, "a full disk (warm-up): the report says it is not a check")

txt = read("full-check.txt")
ok(read("full-check.exit") == "3" and "not finished: the disk ran out of space during" in txt and "Traceback" not in txt,
   "a full disk (check): exit 3 and the text report (%s)" % read("full-check.exit"))
ok("it is not a check and not a pass" in txt, "a full disk (check): the report says it is not a pass")
ok(load("full-check").get("exit") == 3 or "the JSON report could not be written" in txt,
   "a full disk (check): the JSON report is written, or the output says it could not be")

r, txt = not_finished("mem", "memory", "memory ran out", "memory over a given limit")
ok("DYETB_MEMORY_LIMIT_MB" in txt and (r.get("resources") or {}).get("memory_limit_mb") == 150,
   "memory over a given limit: the report names the limit")
big = (r.get("resources") or {}).get("largest_test_process_memory_mb") or 0
ok(big > 80, "memory over a given limit: the report gives the size of the test process that grew (%s MB)" % big)
ok(read("mem.left") == "0", "memory over a given limit: no test process is left running (%s)" % read("mem.left"))
ok("coverage map" in (r.get("not_finished") or {}).get("phase", ""), "memory over a given limit: the phase is the coverage map (%s)"
   % (r.get("not_finished") or {}).get("phase"))

r, txt = not_finished("cg", "memory", "memory ran out", "memory at the container's limit")
ok((r.get("resources") or {}).get("memory_limit_from") == "the container's memory limit",
   "memory at the container's limit: the limit is read from the container (%s MB)" % (r.get("resources") or {}).get("memory_limit_mb"))
ok(read("cg.left") == "0", "memory at the container's limit: no test process is left running (%s)" % read("cg.left"))

r, txt = not_finished("term", "stopped", "dyetb was told to stop", "told to stop")
ok(read("term.left") == "0", "told to stop: no test process is left running (%s)" % read("term.left"))
ok("Finished:" in txt and "Remaining:" in txt, "told to stop: the warm-up says what is finished and what remains")

k = load("kill")
ok(k.get("exit") is None and (k.get("not_finished") or {}).get("reason") == "unknown"
   and (k.get("not_finished") or {}).get("phase") == "coverage map",
   "killed outright: the JSON left behind says not finished, in the coverage map (%s)" % (k.get("not_finished") or {}))

st = read("status.txt")
ok("Traceback" not in st and st != "", "cache-status works after a stopped warm-up (exit %s)" % read("status.exit"))
print("RESOURCE CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
