"""Checks for check_narrow_key_case.sh. Usage: check_narrow_key_case.py OUTDIR"""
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


def inv(n):
    return load(n).get("cache_invalidated") or {}


def by(n):
    return {r: b["entries"] for r, b in (inv(n).get("by_reason") or {}).items()}


def mode(n):
    return (load(n).get("cache_key") or {}).get("pyproject")


for n in ("w0", "w1", "w2", "w3", "w4", "w5"):
    ok(load(n).get("exit") == 0, "%s: the warm-up completes (exit %s)" % (n, load(n).get("exit")))
ok(mode("w0") == "file" and mode("w1") == "narrow", "w0 under the old key, w1 under the narrow key (%s, %s)" % (mode("w0"), mode("w1")))
ok(inv("w1").get("reused") == inv("w1").get("looked_up") == 3,
   "the narrow key reuses the 3 entries stored under the old key (%s of %s)" % (inv("w1").get("reused"), inv("w1").get("looked_up")))
ok(load("w1")["map"].get("from_cache") == 3, "nothing mapped again (%s from the cache)" % load("w1")["map"].get("from_cache"))
ok(inv("w2").get("reused") == inv("w2").get("looked_up") == 3 and not by("w2"),
   "[project] version and dependencies changed: all 3 entries reused (%s, %s)" % (inv("w2").get("reused"), by("w2")))
b3 = (inv("w3").get("by_reason") or {}).get("key", {})
ok(by("w3") == {"key": 3} and [t["file"] for t in b3.get("top") or []] == ["pyproject.toml"],
   "a pytest setting changed: all 3 dropped, caused by pyproject.toml (%s)" % by("w3"))
w4 = load("w4").get("cache_key") or {}
ok(w4.get("pyproject") == "file" and "own command" in (w4.get("why") or ""),
   "a test root with its own command: the old key, and why (%s)" % w4)
b5 = (inv("w5").get("by_reason") or {}).get("key", {})
ok(by("w5") == {"key": 3} and [t["file"] for t in b5.get("top") or []] == ["pyproject.toml"],
   "under the old key a [project] version change drops all 3 again (%s)" % by("w5"))
print("NARROW KEY CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
