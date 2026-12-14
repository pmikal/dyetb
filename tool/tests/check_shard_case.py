"""Checks for check_shard_case.sh. Usage: check_shard_case.py OUTDIR"""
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


def verdicts(r):
    return sorted((b["file"], b["line"], b["col"], b["operator"], b["description"], b["status"]) for b in r["breaks"])


ref = load("ref.json")
sh = [load("shard%d.json" % k) for k in (1, 2, 3)]
ok(ref["warm"]["complete"] and ref["map"]["files_mapped"] == 10, "reference warm-up complete, 10 test files")
files = [set(s["shard"]["files"]) for s in sh]
ok(all(text("shard%d.exit" % k).strip() == "0" and sh[k - 1]["warm"]["complete"] for k in (1, 2, 3)), "each shard complete, exit 0")
ok(not (files[0] & files[1]) and not (files[0] & files[2]) and not (files[1] & files[2])
   and len(files[0] | files[1] | files[2]) == 10, "shards cover the 10 test files once: %s" % [len(f) for f in files])
loads = [s["shard"]["tests"] for s in sh]
ok(max(loads) - min(loads) <= 10, "balanced by test count: %s tests (55 in all)" % loads)
ok(sum(loads) == 55, "tests in all shards: %d" % sum(loads))
ok(sorted(load("shard2again.json")["shard"]["files"]) == sorted(files[1]), "the same shard again gets the same files")
s7 = load("seed7.json")["shard"]
ok(s7["seed"] == 7 and s7["test_files"] >= 1, "another seed gives a valid shard (%d files)" % s7["test_files"])
ok("shard 1 of 3" in text("shard1.err") and "Merge the shard caches" in text("shard1.txt"),
   "a shard says which it is and what to do next")
m = text("merge.txt")
ok(text("merge.exit").strip() == "0" and "10 map entries" in m, "merge: exit 0, 10 map entries (%s)" % m.splitlines()[0][:160])
fin = load("final.json")
ok(fin["warm"]["complete"] and fin["map"]["from_cache"] == 10, "last warm-up maps nothing new (%d from the cache), complete"
   % fin["map"]["from_cache"])
ok(fin["map"]["digest"] == ref["map"]["digest"], "merged map digest equals the reference: %s %s" % (fin["map"]["digest"], ref["map"]["digest"]))
ok("EQUAL" in text("compare.txt"), "every map entry: same tests, outcomes and lines as the reference (%s)"
   % text("compare.txt").strip().replace("\n", "; ")[:200])
cr, cm = load("check_ref.json"), load("check_merged.json")
ok(verdicts(cr) == verdicts(cm) and cr["breaks"], "check verdicts equal with either cache: %d breaks" % len(cr["breaks"]))
ok(cr["map"]["digest"] == cm["map"]["digest"], "check map digests equal")
cut = load("shard1cut.json")
f2 = load("final2.json")
ok(text("shard1cut.exit").strip() == "3" and not cut["warm"]["complete"], "shard 1 cut by its budget, exit 3")
ok(f2["warm"]["complete"] and f2["map"]["from_cache"] < 10 and f2["map"]["digest"] == ref["map"]["digest"],
   "last warm-up maps what the cut shard left (%d from the cache) and gives the reference digest" % f2["map"]["from_cache"])
print("SHARD CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
