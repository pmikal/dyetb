"""Checks for check_phase_budget_case.sh. Usage: check_phase_budget_case.py OUTDIR"""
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
        return fh.read().strip()


for kind in ("warm", "check"):
    i = 1
    while os.path.exists(os.path.join(O, "%s%d.phase" % (kind, i))):
        ph, rc = text("%s%d.phase" % (kind, i)), text("%s%d.exit" % (kind, i))
        try:
            r = load("%s%d.json" % (kind, i))
        except (OSError, ValueError):
            r = {}
        said = ("It stopped during %s" % ph if kind == "warm" else
                "budget ended during %s, before any test ran" % ph if ph == "looking for a changed line that can be broken"
                else "It stopped during %s (" % ph)
        ok(rc == "3" and r.get("budget_ended_in") == ph and said in text("%s%d.txt" % (kind, i)),
           "%s, budget ends during %s: exit %s, named in the JSON and the text" % (kind, ph, rc))
        if kind == "warm":
            a = load("again%d.json" % i)
            ok(text("again%d.exit" % i) == "0" and a["warm"]["complete"], "  and the next warm-up completes")
        i += 1
t = load("tiny.json")
ok(text("tiny.exit") == "3" and t.get("budget_ended_in") == "reading the changed files"
   and "budget ended during reading the changed files" in text("tiny.txt"), "a 1 s budget: ends while reading the changed files, exit 3")
for name in ("real-warm", "real-check"):
    r = load(name + ".json")
    ok(r["timing"]["total_s"] <= 60, "%s on a 4,000-line module: ended in %.1f s of a 60 s budget (exit %s)"
       % (name, r["timing"]["total_s"], text(name + ".exit")))
w = load("real-warm.json")
ok(text("real-warm.exit") == "0" and w["warm"]["complete"], "the real warm-up completes inside the budget")
print("PHASE BUDGET CASE %s" % ("PASS" if not fails else "FAIL"))
