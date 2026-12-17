"""Checks for check_reuse_case.sh. Usage: check_reuse_case.py OUTDIR"""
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


def text(n):
    with open(os.path.join(O, n + ".txt")) as fh:
        return fh.read()


def inv(n):
    return load(n).get("cache_invalidated") or {}


def by(n):
    return {r: b["entries"] for r, b in (inv(n).get("by_reason") or {}).items()}


for n in ("w0", "w1", "w2", "w3", "w4", "c5", "w6"):
    i = inv(n)
    nr = i.get("not_reused_files") or {}
    ok(i.get("looked_up") and i["looked_up"] == i["reused"] + sum(by(n).values()) == i["reused"] + len(nr)
       and all(w.get("reason") and w.get("files") for w in nr.values()),
       "%s: every entry looked up is reused or counted with a reason and a file (%s of %s reused, %s)"
       % (n, i.get("reused"), i.get("looked_up"), by(n)))
    ok(("Cache: %d of %d map entries looked up were reused" % (i.get("reused", -1), i.get("looked_up", -1))) in text(n),
       "%s: the text says how many were reused" % n)
ok(by("w0") == {"never mapped": 3} and "3 never mapped before" in text("w0"), "first warm-up: 3 never mapped (%s)" % by("w0"))
ok(by("w1") == {"new test file": 1} and inv("w1")["reused"] == 3
   and "1 new test files: tests/test_new.py" in text("w1"), "a new test file: named, the other 3 reused (%s)" % by("w1"))
b2 = inv("w2")["by_reason"].get("key", {})
ok(by("w2") == {"key": 4} and b2.get("top") == [{"file": "conftest.py", "entries": 4, "deleted": False}]
   and "conftest.py (4)" in text("w2"),
   "no name record, conftest.py added: all 4 counted, caused by conftest.py (from git) (%s)" % b2.get("top"))
ok(by("w3") == {"entry missing": 1} and "tests/test_beta.py" in text("w3"), "a name record whose entry is gone (%s)" % by("w3"))
ok(by("w4") == {"environment": 4} and "4 stored only with another Python or other installed packages" in text("w4"),
   "entries stored only with another environment (%s)" % by("w4"))
ok(by("c5").get("changed") == 1 and "app/gamma.py (1)" in text("c5"), "a check: the changed module named (%s)" % by("c5"))
b6 = inv("w6")["by_reason"].get("key", {})
c6 = inv("w6")["by_reason"].get("changed", {})
ok(by("w6") == {"key": 1, "changed": 1} and [t["file"] for t in b6.get("top") or []] == ["tests/test_alpha.py"]
   and [t["file"] for t in c6.get("top") or []] == ["app/alpha.py"],
   "test file and its module changed: the key reason names only the test file, the module is named for the other "
   "test file that imports it (%s; %s)" % (b6.get("top"), c6.get("top")))
print("REUSE CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
