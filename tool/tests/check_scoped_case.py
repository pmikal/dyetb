"""Checks for check_scoped_case.sh. Usage: check_scoped_case.py OUTDIR"""
import glob
import json
import os
import sys

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def text(n):
    with open(os.path.join(O, n)) as fh:
        return fh.read()


LABEL = "the tests for this change do not notice"
r, ix, old = (json.loads(text(n + ".json")) for n in ("plain", "index", "old"))
at = {b["line"]: b["status"] for b in r["breaks"]}
ok(at.get(5) == "survived", "price() is run and not checked: survived (%s)" % at.get(5))
ok(at.get(10) == "caught" and at.get(11) == "caught", "discount() is checked: caught (%s, %s)" % (at.get(10), at.get(11)))
ok(at.get(17) == "caught", "a value the first test caches and the second checks: caught (%s)" % at.get(17))
ok([x["line"] for x in r["not_run"]] == [22], "unused() is listed as not run by these tests (%s)" % [x["line"] for x in r["not_run"]])
ok(text("plain.exit").strip() == "1", "exit 1 with a finding")
ok([x["label"] for x in r["findings"]] == [LABEL], "the finding is labelled for these tests only")
ok(all("no test notice" not in text(n).lower() for n in ("plain.txt", "index.txt")), "the text never says no test noticed")
ok(not text("old-ran.txt") and not text("old-ran-index.txt"), "the older test was never run")
ok(not text("left.txt"), "nothing was stored in .dyetb (no map, no cache)")
ok(list(r["set_aside"]) == ["tests/test_new.py::test_wrong"], "a named test that fails on unchanged code judges nothing")
ok(r["findings"][0]["other_tests"] is None, "without an index nothing is said about other tests")
o = ix["findings"][0]["other_tests"]
ok(o["count"] == 1 and o["tests"] == ["tests/test_old.py::test_price"] and not o["same_version"],
   "with an index the older test of price() is named, for an earlier version of it (%s)" % o)
o = ix["not_run"][0]["other_tests"]
ok(not o["known"] and o["file_known"], "a new function is not in the index, and that is said (%s)" % o)
md = "".join(open(f).read() for f in glob.glob(os.path.join(O, "tasks", "*.md")))
ok(LABEL in md and "test_old.py::test_price" in md and "no test noticed" not in md, "the task carries the label and the other test")
ok("verify %s tests/test_new.py" % ix["findings"][0]["id"] in md, "the task's verify command names the change's own test file")
ok(text("verify-weak.exit").strip() == "1", "verify refuses the unchanged tests")
ok(text("verify-strong.exit").strip() == "0", "verify accepts them once one fails on the break")
ok(text("fixed.exit").strip() == "0", "the check then finds nothing (%s)" % text("fixed.exit").strip())
ok(text("gone.exit").strip() == "2" and "no such test file" in text("gone.txt"), "a file that does not exist: exit 2")
ok({b["line"]: b["status"] for b in old["breaks"]} == {5: "caught"} and [x["line"] for x in old["not_run"]] == [10, 11, 16, 17, 22],
   "naming the older file judges by that file only (%s)" % [x["line"] for x in old["not_run"]])
print("SCOPED CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
