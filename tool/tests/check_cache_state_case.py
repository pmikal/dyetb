"""Checks for check_cache_state_case.sh. Usage: check_cache_state_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []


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


def first(name):
    return text(name).splitlines()[0]


cold, part, comp, off, none = (load(n + ".json") for n in ("cold", "partial", "complete", "off", "none"))
ok(cold["cache_state"]["state"] == "cold" and first("cold.txt").startswith("dyetb check: cold cache, nothing judged."),
   "cold cache, nothing judged, on the first line: %s" % first("cold.txt")[:100])
ok("Cache: cold (none of the 8 test files this change needs was mapped earlier)." in text("cold.txt"), "cold: the cache line")
ok(text("cold.exit").strip() == "3" and cold.get("setup_unfinished"), "cold: the budget ended in setup (exit 3)")
ps = part["cache_state"]
ok(ps["state"] == "partial" and 0 < ps["percent"] < 100 and first("partial.txt").startswith(
    "dyetb check: partial cache (%d%% mapped earlier), nothing judged." % ps["percent"]),
   "partial cache with percent, nothing judged, on the first line: %s" % first("partial.txt")[:100])
ok("Cache: partial, %d%% (%d of the 8 test files this change needs were mapped earlier)." % (ps["percent"], ps["mapped_earlier"])
   in text("partial.txt"), "partial: the cache line")
ok(comp["cache_state"] == {"state": "complete", "percent": 100, "mapped_earlier": 8, "needed": 8, "unit": "test files"}
   and "Cache: complete (8 of the 8 test files this change needs were mapped earlier)." in text("complete.txt")
   and first("complete.txt").startswith("dyetb check: ") and "nothing judged" not in first("complete.txt"),
   "complete: stated, and the first line is the usual one")
ok(any(b["status"] in ("caught", "survived") for b in comp["breaks"]), "complete: breaks judged")
ok(off["cache_state"]["state"] == "off" and "Cache: off (--no-cache)" in text("off.txt"), "--no-cache: off")
ok(none["cache_state"]["state"] == "not needed" and "Cache: not needed (no changed Python lines, so no test was run)." in text("none.txt"),
   "nothing changed: not needed")
cm = text("action-cold/comment.md")
ok("**Cold cache, nothing judged.** This is not \"no weak tests\"" in cm and "cache cold" in cm,
   "the Action's comment leads with it: %s" % [ln for ln in cm.splitlines() if "Cold" in ln][:1])
print("CACHE STATE CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
