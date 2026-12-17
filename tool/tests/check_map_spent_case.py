"""Checks for check_map_spent_case.sh. Usage: check_map_spent_case.py OUTDIR"""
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
    with open(os.path.join(O, n + ".json")) as fh:
        return json.load(fh)


def status(r, func):
    return sorted({b["status"] for b in r.get("breaks", []) if b["file"] == "app/core.py" and b.get("func") == func})


s = load("spent")
t, b, w = s["timing"], s["budget"], s.get("widening") or {}
before_widening = t.get("setup_s", 0) + t.get("breaking_s", 0)
ok(before_widening > 0.2 * 200, "the narrow phase ran past the share's 40 s (setup + breaking %.1f s)" % before_widening)
ok(w.get("complete") is True and not w.get("unmapped_files") and not w.get("stopped_by"),
   "the wider map still ran: tests/test_wide.py mapped (%s)" % {k: w.get(k) for k in ("complete", "unmapped_files", "stopped_by")})
ok(b.get("map_spent_s") is not None and 15 <= b["map_spent_s"] <= b.get("map_allowance_s", 0),
   "time spent mapping is counted and within the share (%s of %s s)" % (b.get("map_spent_s"), b.get("map_allowance_s")))
ok(status(s, "half") == ["caught"] and status(s, "triple") == ["caught"],
   "half() and triple() are judged with the wider tests: caught (%s, %s)" % (status(s, "half"), status(s, "triple")))
ok(not s.get("not_judged_map") and not s.get("findings"), "nothing is left not judged or not certain (%s, %d findings)"
   % (s.get("not_judged_map"), len(s.get("findings", []))))
ok(s["exit"] == 0, "exit 0 (%s)" % s["exit"])

r = load("share")
w2 = r.get("widening") or {}
ok(w2.get("stopped_by") == "share" and w2.get("unmapped_files") == ["tests/test_wide.py"],
   "a 6%% share stops the wider map, and the report says the share stopped it (%s)"
   % {k: w2.get(k) for k in ("stopped_by", "unmapped_files")})
ok(r["budget"]["used_s"] < 0.9 * 200, "budget was left when the share stopped the map (%.0f s used)" % r["budget"]["used_s"])
fs = {x.get("func"): x for x in r.get("findings", [])}
h = fs.get("half") or {}
ca = h.get("checked_against", "")
ok(h.get("certain") is False and "the mapping share of the budget ended (--map-share)" in ca and "budget ended" not in ca.replace("share of the budget ended", ""),
   "half(): not certain, labelled with the mapping share, not the budget (%s)" % ca)
core = r["files"]["app/core.py"]
ok(26 in set(core.get("not_judged_map", [])), "triple() (only the unmapped wider test runs it) is not judged: map incomplete (%s)"
   % core.get("not_judged_map"))
txt = open(os.path.join(O, "share.txt")).read()
ok("mapping share of the budget ended" in txt and "not mapped before the budget ended" not in txt
   and "The budget ended during the wider check" not in txt,
   "the text names the mapping share, never the budget, as what stopped the map")
print("map spent case: %d failed" % len(fails))
sys.exit(1 if fails else 0)
