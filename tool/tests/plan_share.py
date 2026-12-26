"""How much of a suite would `select` skip for typical changes? One recording at HEAD, then for each recent commit its
source change is taken back on top of HEAD (when that applies cleanly) and a plan is made. No test is run for the plans, so
this says nothing about misses: replay_fixes.py does that. Cheap enough for large suites.
Usage: plan_share.py REPO SRC_DIR N OUT.json INDEX (of a full recording of HEAD, made in this environment)"""
import collections
import json
import os
import subprocess
import sys

repo, src, n, out, index = sys.argv[1:6]
TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git(*a, text=None):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, input=text)


rows, tried = [], 0
for c in git("rev-list", "--no-merges", "HEAD").stdout.split():
    if len(rows) >= int(n) or tried >= 5 * int(n):
        break
    d = git("diff", c, c + "~1", "--", src).stdout
    if not d.strip():
        continue
    tried += 1
    if git("apply", text=d).returncode:
        continue
    row = {"commit": c[:12], "files": git("diff", "--name-only").stdout.split()}
    for model in ("names", "module"):
        p = subprocess.run([sys.executable, "-m", "dyetb", "select", "--index", index, "--env", "current", "--model", model, "--base", "HEAD", "--json", "-"],
                           cwd=repo, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": TOOL})
        plan = json.loads(p.stdout)
        whys = collections.Counter("%s %s: %s" % (r.get("file") or r.get("flag") or "", r.get("unit", ""), r["change"]) for t in plan["run"]["tests"] for r in t["reasons"][:1])
        row[model] = {"skip": plan["counts"]["skip"], "of": plan["counts"]["recorded"], "why": whys.most_common(3)}
    rows.append(row)
    git("checkout", "-q", "--", ".")
    git("clean", "-fdq", "--", src)
    with open(out, "w") as fh:
        json.dump(rows, fh, indent=1)
for m in ("names", "module"):
    s = sorted(r[m]["skip"] / max(1, r[m]["of"]) for r in rows)
    print(m, "changes", len(s), "mean share skipped", round(sum(s) / max(1, len(s)), 3), "median", round(s[len(s) // 2], 3) if s else None,
          "nothing skipped in", sum(x < 0.02 for x in s))
