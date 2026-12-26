"""Real regressions, put back. For commits that change both source and tests: record the full suite at the commit, put
the source files back as they were before it (the bug returns, its tests stay), plan, run the FULL suite, compare.
A failing test in `skip` is a miss. Usage: replay_fixes.py REPO SRC N OUT.json [K/M] [-- pytest args]"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

from replay_history import BAD, outcomes

argv = sys.argv[1:]
extra = argv[argv.index("--") + 1:] if "--" in argv else []
argv = argv[:argv.index("--")] if "--" in argv else argv
repo, src, n, out = os.path.abspath(argv[0]), argv[1].rstrip("/") + "/", int(argv[2]), argv[3]
k, m = map(int, (argv[4] if len(argv) > 4 else "1/1").split("/"))
TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
env = {**os.environ, "PYTHONPATH": TOOL, "PYTHONDONTWRITEBYTECODE": "1"}


def sh(*a):
    return subprocess.run(a, cwd=repo, env=env, capture_output=True, text=True)


def dyetb(*a):
    return sh(sys.executable, "-m", "dyetb", *a)


todo = []
for c in sh("git", "rev-list", "--no-merges", "HEAD").stdout.split():
    fs = sh("git", "diff", "--name-only", c + "~1", c).stdout.split()
    s = [f for f in fs if f.startswith(src) and f.endswith(".py")]
    if s and any("test" in f and f.endswith(".py") and f not in s for f in fs) and len(fs) < 30:
        todo.append((c, s))
rows, unusable = [], 0
for c, files in todo[k - 1::m]:
    if len(rows) >= n:
        break
    tmp = tempfile.mkdtemp()
    ix, rec, full = (os.path.join(tmp, x) for x in ("i", "rec", "full"))
    suite = ("--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra)
    if sh("git", "checkout", "-q", "--force", c).returncode:
        continue
    dyetb("record", "--out", rec, *suite)
    before = outcomes(rec)
    if not before:      # the suite does not run at this commit: no evidence either way
        unusable += 1
        shutil.rmtree(tmp, ignore_errors=True)
        if unusable >= 5 and not rows:
            break
        continue
    dyetb("merge", rec, "--index", ix)
    for f in files:
        if sh("git", "checkout", "-q", c + "~1", "--", f).returncode:
            sh("git", "rm", "-qf", f)         # added by the fix
    row = {"commit": c[:12], "files": files, "tests": len(before)}
    for model in ("module", "names"):
        dyetb("select", "--index", ix, "--env", "current", "--model", model, "--base", c, "--json", os.path.join(tmp, model))
    r = dyetb("record", "--out", full, *suite)
    now = outcomes(full)
    fell = {t for t, o in before.items() if o not in BAD and now.get(t) in BAD}
    lost = {t for t, o in before.items() if o not in BAD and t not in now}
    if r.returncode in (0, 1):      # the run was whole: these ids change with every run (a time in a parameter)
        lost = set()
    row.update(failing=len(fell), not_run=len(lost), exit=r.returncode)
    for model in ("module", "names"):
        with open(os.path.join(tmp, model)) as fh:
            d = json.load(fh)
        skip = set(d["skip"])
        cand = {t["id"] for t in d["run"]["tests"] if t["candidate"]}
        order = [t["id"] for t in d["run"]["tests"]]
        first = next((i + 1 for i, t in enumerate(order) if t in fell), None)
        maybe = sorted((fell | lost) & skip)
        if maybe:       # does it fail on its own with the bug in place, or only because the session broke or a neighbour failed?
            dyetb("record", "--out", full + model, "--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *maybe[:200])
            alone = outcomes(full + model)
            row[model + "_suspected"] = len(maybe)
            maybe = [t for t in maybe[:200] if alone.get(t) in BAD or t not in alone]
        row[model] = {"share": round(len(skip) / max(1, len(before)), 3), "missed": maybe[:20], "candidates": len(cand),
                      "false_green": bool(fell) and not fell - skip, "failing_that_are_candidates": len(fell & cand), "first_failure_at": first, "run": len(order)}
    rows.append(row)
    sh("git", "reset", "-q", "--hard")
    shutil.rmtree(tmp, ignore_errors=True)
    with open(out, "w") as fh:
        json.dump(rows, fh, indent=1)
red = [r for r in rows if r["failing"] or r["not_run"]]
med = lambda x: sorted(x)[len(x) // 2] if x else None  # noqa: E731
print(json.dumps({"repo": os.path.basename(repo), "fixes": len(rows), "suite_did_not_run": unusable, "that_fail_a_test": len(red), "failing_tests": sum(r["failing"] for r in red),
                  **{mo: {"mean_skipped": round(sum(r[mo]["share"] for r in rows) / max(1, len(rows)), 3), "false_green": sum(r[mo]["false_green"] for r in red), "missed_tests": sum(len(r[mo]["missed"]) for r in red),
                          "fixes_with_a_miss": [r["commit"] for r in red if r[mo]["missed"]],
                          "failing_that_are_candidates": sum(r[mo]["failing_that_are_candidates"] for r in red),
                          "median_position_of_first_failure": med([r[mo]["first_failure_at"] for r in red if r[mo]["first_failure_at"]])}
                     for mo in ("module", "names")}}))
