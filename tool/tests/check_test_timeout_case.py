"""Checks for check_test_timeout_case.sh. Usage: check_test_timeout_case.py OUTDIR"""
import json
import os
import sys

O = sys.argv[1]
fails = []
HANG = ["tests/test_hang.py::test_ignores_interrupts", "tests/test_hang.py::test_sleeps_forever"]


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
    with open(os.path.join(O, n)) as fh:
        return fh.read().strip()


w, c = load("warm"), load("check")
ok(w.get("exit") == 0 and (w.get("warm") or {}).get("complete"), "the warm-up completes (exit %s, complete %s)"
   % (w.get("exit"), (w.get("warm") or {}).get("complete")))
ok(int(read("warm.wall")) < 120, "the warm-up is not held up by the tests that never end (%s s)" % read("warm.wall"))
ok(w.get("timed_out") == HANG and w.get("test_timeout_s") == 3, "the warm-up lists both as timed out (%s)" % w.get("timed_out"))
mt = (w.get("map") or {}).get("tests")
ok(mt == 6, "all 6 tests are in the map, the two after a hang included (%s)" % mt)
sa = w.get("set_aside") or {}
ok(sorted(sa) == HANG and all(v.endswith("timed out") for v in sa.values()), "both set aside as timed out (%s)" % sa)
ok(c.get("exit") in (0, 1) and int(read("check.wall")) < 120, "the check finishes (exit %s, %s s)" % (c.get("exit"), read("check.wall")))
ok(c.get("timed_out") == HANG, "the check lists both as timed out (%s)" % c.get("timed_out"))
caught = sorted({b["line"] for b in c.get("breaks", []) if b["file"] == "app/calc.py" and b["status"] == "caught"})
ok(caught == [2, 6], "the breaks in app/calc.py are judged by the other tests and caught (%s)" % caught)
txt = read("check.txt")
ok("Tests stopped by the per-test timeout (3 s; --test-timeout)" in txt and "test_sleeps_forever" in txt,
   "the text report lists them")
ok(read("bad.exit") == "2" and "test_timeout is a number of seconds" in read("bad.txt"),
   "a test_timeout that is not a number stops dyetb with exit 2 (%s)" % read("bad.exit"))
print("TEST TIMEOUT CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
