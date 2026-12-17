"""Checks for check_invalidation_case.sh. Usage: check_invalidation_case.py OUTDIR"""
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


def top(n):
    return [(t["file"], t["entries"]) for t in inv(n).get("top", [])]


ok("cache_invalidated" in load("w0") and inv("w0").get("entries") == 0,
   "first warm-up: nothing to discard, and the JSON says so (%s)" % inv("w0"))
ok("changed or was deleted" not in text("w0"), "first warm-up: no entry counted as no longer valid")
ok(inv("w1").get("entries") == 1 and top("w1") == [("app/beta.py", 1)],
   "a changed module: 1 entry, caused by app/beta.py (%s)" % top("w1"))
ok(inv("w1").get("stored") == 4 and "3 of 4 map entries looked up were reused (75%)" in text("w1")
   and "1 a file they depend on changed or was deleted: app/beta.py (1)" in text("w1"),
   "the warm-up says it in the text, of the 4 stored entries")
ok(inv("w2").get("entries") == 4 and top("w2")[:1] == [("app/__init__.py", 4)],
   "the package __init__.py: 4 entries, all caused by it (%s)" % top("w2"))
ok(inv("w3").get("entries") == 4 and top("w3") == [("pyproject.toml", 4)],
   "a config file in every entry's key: 4 entries, caused by pyproject.toml (%s)" % top("w3"))
ok(inv("w4").get("entries") == 1 and top("w4") == [("tests/test_gamma.py", 1)],
   "a changed test file: its own entry, caused by itself (%s)" % top("w4"))
i5 = inv("w5")
ok(i5.get("entries") == 1 and i5.get("files_changed") == 12 and len(i5.get("top", [])) == 10
   and all(n == 1 for _, n in top("w5")),
   "twelve changed modules behind one entry: 12 files, the top 10 listed (%s)" % i5)
ok("and 2 more" in text("w5"), "the text names ten and says 2 more")
i6 = inv("c6")
ok(i6.get("entries", 0) >= 1 and ("app/alpha.py", 1) in top("c6"),
   "a check: the entry alpha's change invalidated, in the JSON (%s)" % i6)
ok("map entries looked up were reused" in text("c6") and "app/alpha.py (1)" in text("c6"), "a check: the same in the text")
print("INVALIDATION CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
