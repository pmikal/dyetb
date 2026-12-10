"""Agent mode on the five example builds: dyetb check --tasks, dyetb verify, dyetb verify --all,
and the PR comment's task text. Runs inside dyetb-tool:1 (the builds at /e, this folder at /h,
the Action at /action). Usage: check_agent_case.py OUTDIR

For three findings (p4 csv_watcher.py:63, p5 expiry_reminder.py:49 and :72) three hand-written
tests: a correct one must verify; one that cannot fail and one that fails on the real code must be
rejected, each naming the half that failed. Marks: p1's finding (a commit after CREATE TABLE, which
sqlite commits by itself: no test can tell) and p4 csv_watcher.py:60 are marked not useful; verify
--all counts them on their own, also after check --tasks runs again."""
import hashlib
import json
import os
import shutil
import subprocess
import sys

O = sys.argv[1]
os.makedirs(O, exist_ok=True)
H = "/h/agent_case"
BUILDS = {"p1": "todo_api", "p2": "weather_cli", "p3": ".", "p4": "csv_watcher", "p5": "reminder"}
TARGETS = {("p4", "csv_watcher.py", 63): "p4_dir_named_csv", ("p5", "expiry_reminder.py", 49): "p5_subject",
           ("p5", "expiry_reminder.py", 72): "p5_commit"}
ok = True


def check(name, cond, got=""):
    global ok
    ok &= bool(cond)
    print("%s  %s%s" % ("ok  " if cond else "FAIL", name, ("  (got %s)" % (got,)) if not cond and got != "" else ""), flush=True)


def sh(cmd, cwd, name):
    p = subprocess.run(cmd, cwd=cwd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    with open(os.path.join(O, name + ".txt"), "w") as fh:
        fh.write(p.stdout)
    with open(os.path.join(O, name + ".err"), "w") as fh:
        fh.write(p.stderr)
    return p.returncode, p.stdout, p.stderr


def jload(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def tree_hash(d):
    h = hashlib.sha256()
    for dp, dn, fn in os.walk(d):
        dn[:] = sorted(x for x in dn if x not in (".dyetb", "__pycache__"))
        for f in sorted(fn):
            p = os.path.join(dp, f)
            h.update(os.path.relpath(p, d).encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


tasks_of = {}
for p, sub in BUILDS.items():
    d = "/tmp/agent/" + p
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(os.path.join("/e", p, sub), d, ignore=shutil.ignore_patterns("__pycache__"))
    code, out, err = sh("python -m dyetb check --all --no-cache --quiet --tasks .dyetb/tasks --json %s/%s-check.json" % (O, p), d, p + "-check")
    r = jload("%s/%s-check.json" % (O, p))
    td = os.path.join(d, ".dyetb", "tasks")
    idx = jload(os.path.join(td, "index.json"))
    if r is None or idx is None:
        check("%s: check --tasks wrote its report and task index" % p, False, (code, err.strip()[-200:]))
        continue
    ids = idx["tasks"]
    fids = [x["id"] for x in r["findings"]]
    check("%s: one task per finding (%d)" % (p, len(fids)), sorted(ids) == sorted(fids) and r.get("tasks", {}).get("written") == len(fids), (ids, fids))
    for x in r["findings"]:
        md = open(os.path.join(td, x["id"] + ".md")).read()
        tj = json.load(open(os.path.join(td, x["id"] + ".json")))
        tasks_of[(p, x["file"], x["line"])] = (d, tj)
        need = ["Finding: `%s`" % x["id"], "File: `%s`, line %d" % (x["file"], x["line"]), "```diff\n--- a/" + x["file"],
                "Write a test that passes on the current code and fails with this diff applied. Add a new test, do not edit existing tests or source.",
                "dyetb verify %s %s" % (x["id"], tj["suggested_test_file"]),
                "## If no test can tell the two versions apart", "do not write a test",
                'dyetb mark %s not-useful --reason "..."' % x["id"]]
        check("%s %s:%d: task file has id, file and line, the diff, the goal and the verify command" % (p, x["file"], x["line"]),
              all(n in md for n in need), [n for n in need if n not in md])
        passed = [t for t, o in x["results"].items() if o == "passed"]
        check("%s %s:%d: up to three tests that ran the line and passed" % (p, x["file"], x["line"]),
              tj["tests_that_ran_and_passed"] == sorted(passed)[:3] and len(tj["tests_that_ran_and_passed"]) <= 3, tj["tests_that_ran_and_passed"])
        check("%s %s:%d: the JSON report carries the same task text" % (p, x["file"], x["line"]),
              x.get("diff") == tj["diff"] and x.get("task", "").startswith("# dyetb task %s" % x["id"]))
        if not md.count("\n+") >= 1 or not md.count("\n-") >= 1:
            check("%s %s:%d: the diff has a removed and an added line" % (p, x["file"], x["line"]), False)

missing = [k for k in TARGETS if k not in tasks_of]
check("the three target findings are present", not missing, missing)
for key, stem in TARGETS.items():
    if key not in tasks_of:
        continue
    d, tj = tasks_of[key]
    fid = tj["id"]
    tests_dir = os.path.dirname(tj["suggested_test_file"])
    before = tree_hash(d)
    results = {}
    for kind in ("good", "cannot_fail", "fails_on_real"):
        rel = "%s/test_x_%s_%s.py" % (tests_dir, stem, kind)
        shutil.copy(os.path.join(H, "%s_%s.py" % (stem, kind)), os.path.join(d, rel))
        before = tree_hash(d)
        code, out, err = sh("python -m dyetb verify %s %s --json %s/%s-%s.json" % (fid, rel, O, stem, kind), d, "%s-%s" % (stem, kind))
        results[kind] = (code, out, err)
        check("%s %s: verify never touches the working tree" % (stem, kind), tree_hash(d) == before)
        os.unlink(os.path.join(d, rel))
    code, out, _ = results["good"]
    check("%s good: exit 0, \"verified\"" % stem, code == 0 and out.startswith("verified %s" % fid), (code, out[:200]))
    code, out, _ = results["cannot_fail"]
    check("%s cannot fail: exit 1, rejected: the break half failed" % stem,
          code == 1 and out.startswith("not verified") and "with the break applied the test still passed" in out
          and "The half that failed: the break" in out, (code, out[:300]))
    code, out, _ = results["fails_on_real"]
    check("%s fails on real code: exit 1, rejected: the current-code half failed" % stem,
          code == 1 and out.startswith("not verified") and "on the current code the test failed" in out
          and "The half that failed: the current code" in out and "assert" in out, (code, out[:300]))
    rec = ((jload("%s/%s-good.json" % (O, stem)) or {}).get("results") or [{}])[0]
    check("%s good: two runs on the current code, two with the break" % stem,
          [x["code"] for x in rec.get("runs", [])] == ["current", "current", "break", "break"], [x["code"] for x in rec.get("runs", [])])

# verify --all: p4 (63 has a correct test at the suggested path, 60 none) and p5 (49 correct, 72 cannot fail)
for p, plan in (("p4", {("csv_watcher.py", 63): "p4_dir_named_csv_good"}),
                ("p5", {("expiry_reminder.py", 49): "p5_subject_good", ("expiry_reminder.py", 72): "p5_commit_cannot_fail"})):
    d = "/tmp/agent/" + p
    for (f, ln), src in plan.items():
        if (p, f, ln) in tasks_of:
            shutil.copy(os.path.join(H, src + ".py"), os.path.join(d, tasks_of[(p, f, ln)][1]["suggested_test_file"]))
    before = tree_hash(d)
    code, out, err = sh("python -m dyetb verify --all .dyetb/tasks --json %s/%s-all.json" % (O, p), d, p + "-all")
    s = (jload("%s/%s-all.json" % (O, p)) or {}).get("summary", {})
    if p == "p4":
        check("p4 --all: verified 1, not verified 0, no test yet 1; exit 0", s == {"tasks": 2, "verified": 1, "not_verified": 0, "no_test_yet": 1, "marked_not_useful": 0}
              and code == 0 and "verified: 1" in out and "no test yet: 1" in out, (code, s))
    else:
        check("p5 --all: verified 1, not verified 1, no test yet 0; exit 1", s == {"tasks": 2, "verified": 1, "not_verified": 1, "no_test_yet": 0, "marked_not_useful": 0}
              and code == 1 and "not verified: 1" in out, (code, s))
    check("%s --all: working tree untouched" % p, tree_hash(d) == before)
code, out, _ = sh("python -m dyetb verify --all .dyetb/tasks", "/tmp/agent/p3", "p3-all")
check("p3 --all with no test written: exit 4, every task \"no test yet\"", code == 4 and "verified: 0" in out and "no test yet: %d" % len(
    [k for k in tasks_of if k[0] == "p3"]) in out, (code, out[:300]))

# budget, a changed source, roots from the configuration
if ("p5", "expiry_reminder.py", 49) in tasks_of:
    d, tj = tasks_of[("p5", "expiry_reminder.py", 49)]
    rel = tj["suggested_test_file"]          # the correct test from --all is still there
    code, out, err = sh("python -m dyetb verify %s %s --budget 1s" % (tj["id"], rel), d, "p5-budget")
    check("p5 --budget 1s: exit 3, says the budget ran out", code == 3 and "budget ran out" in out, (code, out[:200]))
    shutil.copytree(d, "/tmp/agent/p5-roots", ignore=shutil.ignore_patterns("__pycache__"))
    with open("/tmp/agent/p5-roots/.dyetb.toml", "w") as fh:
        fh.write('[[roots]]\npath = "tests"\ncwd = "tests"\ncommand = ["python", "-m", "pytest", "-p", "no:cacheprovider"]\n')
    code, out, err = sh("python -m dyetb verify %s %s" % (tj["id"], rel), "/tmp/agent/p5-roots", "p5-roots")
    check("p5 with configured roots (cwd tests): verified", code == 0 and out.startswith("verified"), (code, out[:300], err[-300:]))
    os.makedirs("/tmp/agent/p5-roots/extra")
    shutil.copy(os.path.join(H, "p5_subject_good.py"), "/tmp/agent/p5-roots/extra/test_outside.py")
    code, out, err = sh("python -m dyetb verify %s extra/test_outside.py" % tj["id"], "/tmp/agent/p5-roots", "p5-roots-outside")
    check("p5 with configured roots: a test under no root cannot be verified (exit 2, says why)",
          code == 2 and "under none of the test roots" in out, (code, out[:300]))
    src = os.path.join(d, "expiry_reminder.py")
    orig = open(src).read()
    with open(src, "a") as fh:
        fh.write("\n# edited\n")
    code, out, err = sh("python -m dyetb verify %s %s" % (tj["id"], rel), d, "p5-changed-source")
    with open(src, "w") as fh:
        fh.write(orig)
    check("p5 source changed since the task: exit 2, refuses", code == 2 and "has changed since the task was written" in out, (code, out[:300]))

# dyetb mark ID not-useful: counted on its own by verify --all, kept across check --tasks
p1 = [tj for (p, f, ln), (d, tj) in tasks_of.items() if p == "p1"]
check("p1: one finding (the commit after CREATE TABLE)", len(p1) == 1 and p1[0]["file"] == "app.py", [t["file"] for t in p1])
if p1:
    d, fid = "/tmp/agent/p1", p1[0]["id"]
    code, out, err = sh("python -m dyetb mark %s not-useful --reason 'sqlite commits CREATE TABLE itself'" % fid, d, "p1-mark")
    check("p1 mark: exit 0", code == 0, (code, err[-200:]))
    for run in ("before", "after"):
        if run == "after":
            code, out, err = sh("python -m dyetb check --all --no-cache --quiet --tasks .dyetb/tasks --json %s/p1-check-again.json" % O, d, "p1-check-again")
            r = jload("%s/p1-check-again.json" % O) or {}
            idx = jload(os.path.join(d, ".dyetb/tasks/index.json")) or {}
            check("p1 check again: the marked finding is hidden, its task files kept and listed as marked",
                  fid in (r.get("marked_hidden") or []) and not r.get("findings") and idx.get("marked") == [fid]
                  and os.path.exists(os.path.join(d, ".dyetb/tasks", fid + ".md")), (r.get("marked_hidden"), idx))
        code, out, err = sh("python -m dyetb verify --all .dyetb/tasks --json %s/p1-all-%s.json" % (O, run), d, "p1-all-" + run)
        s1 = (jload("%s/p1-all-%s.json" % (O, run)) or {}).get("summary", {})
        check("p1 --all (%s a new check): marked not useful 1, nothing else; exit 0; the reason is shown" % run,
              code == 0 and s1 == {"tasks": 1, "verified": 0, "not_verified": 0, "no_test_yet": 0, "marked_not_useful": 1}
              and "marked not useful: 1" in out and "sqlite commits CREATE TABLE itself" in out, (code, s1, out[:300]))
if ("p4", "csv_watcher.py", 60) in tasks_of:
    d, tj = tasks_of[("p4", "csv_watcher.py", 60)]
    sh("python -m dyetb mark %s not-useful --reason 'test reason'" % tj["id"], d, "p4-mark")
    code, out, err = sh("python -m dyetb verify --all .dyetb/tasks --json %s/p4-all-marked.json" % O, d, "p4-all-marked")
    s4 = (jload("%s/p4-all-marked.json" % O) or {}).get("summary", {})
    check("p4 --all after marking :60: verified 1, no test yet 0, marked not useful 1; exit 0",
          code == 0 and s4 == {"tasks": 2, "verified": 1, "not_verified": 0, "no_test_yet": 0, "marked_not_useful": 1}, (code, s4))

# the PR comment carries each finding's task, collapsed
sys.path.insert(0, "/action")
os.environ["DYETB_OUT"] = "/tmp/agent/p5-out"
os.makedirs("/tmp/agent/p5-out", exist_ok=True)
if os.path.exists("%s/p5-check.json" % O):
    shutil.copy("%s/p5-check.json" % O, "/tmp/agent/p5-out/report.json")
json.dump({"kind": "findings", "exit": 1}, open("/tmp/agent/p5-out/status.json", "w"))
import comment  # noqa: E402
L, kind = comment.render()
body = "\n".join(L)
open(os.path.join(O, "p5-comment.md"), "w").write(body)
r5 = jload("%s/p5-check.json" % O) or {"findings": [None]}
check("comment: one collapsed task per finding",
      body.count("<details><summary>Task for <code>") == len(r5["findings"]) and all(
          x and ("Task for <code>%s</code>" % x["id"]) in body and ("dyetb verify %s" % x["id"]) in body for x in r5["findings"]), body[-500:])
check("comment: says how to get the task files", "dyetb check --tasks .dyetb/tasks" in body)
print("AGENT CASE: %s" % ("PASS" if ok else "FAIL"))
