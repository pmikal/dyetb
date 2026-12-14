"""Checks for check_stop_case.sh. Usage: check_stop_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []
SLACK = 2.0      # writing the report and removing the copy, after the work stops


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(name):
    with open(os.path.join(O, name)) as fh:
        return json.load(fh)


def text(name):
    with open(os.path.join(O, name)) as fh:
        return fh.read()


d, n, r, u, c = load("default.json"), load("nine.json"), load("resumed.json"), load("units.json"), load("check.json")
ok(d["stop_before_s"] == 2.0 and text("default.exit").strip() == "3",
   "default: stops 10%% of a 20 s budget early (%s s), cut, exit 3" % d["stop_before_s"])
ok(d["timing"]["total_s"] <= 18 + SLACK, "default: ended at %.1f s, before 18 s + %.0f s" % (d["timing"]["total_s"], SLACK))
ok(n["stop_before_s"] == 9.0 and n["timing"]["total_s"] <= 11 + SLACK and text("nine.exit").strip() == "3",
   "--stop-before 0.15 (minutes): stops 9 s early, ended at %.1f s" % n["timing"]["total_s"])
msg = text("nine.txt")
ok("(work stopped 9 s before its end, --stop-before, so the cache can be saved)" in msg, "the summary says why it stopped early")
ok("Finished parts are kept in the cache" in msg and n["warm"]["map"]["mapped"] > 0, "and that its progress is kept (%d test files mapped)"
   % n["warm"]["map"]["mapped"])
ok(r["warm"]["complete"] and r["map"]["from_cache"] == n["warm"]["map"]["mapped"], "the next warm-up resumes from it and completes")
ok(u["stop_before_s"] == 30.0, "--stop-before 30s: %s s" % u["stop_before_s"])
ok(c["stop_before_s"] == 0.0, "dyetb check keeps its old margin by default (stop_before_s %s)" % c["stop_before_s"])
print("STOP CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
