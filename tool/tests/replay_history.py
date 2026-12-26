"""Shadow mode over real history. For consecutive commits, oldest first: plan with the index as it stands, run the FULL
suite under `dyetb record`, compare the failures with the plan (`dyetb measure`), then merge the records.
A failure is counted against the plan only when the same test passed at the commit before (a new failure).
Usage: replay_history.py REPO N OUT.json [--skip K] [--every E] [-- pytest args]"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

BAD = ("failed", "error", "timed out")


def outcomes(d):
    got = {}
    for f in os.listdir(d) if os.path.isdir(d) else ():
        if ".jsonl" in f and not f.endswith(".sig"):
            for ln in open(os.path.join(d, f), encoding="utf-8"):
                if ln.startswith('{"k":"test"'):
                    t = json.loads(ln)
                    got[t["n"]] = t["o"]
    return got


def main():
    argv = sys.argv[1:]
    extra = argv[argv.index("--") + 1:] if "--" in argv else []
    argv = argv[:argv.index("--")] if "--" in argv else argv


    def opt(name, default):
        if name in argv:
            i = argv.index(name)
            v = int(argv[i + 1])
            del argv[i:i + 2]
            return v
        return default


    back, every = opt("--skip", 0), opt("--every", 1)
    repo, n, out = os.path.abspath(argv[0]), int(argv[1]), argv[2]
    TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "PYTHONPATH": TOOL + os.pathsep + os.environ.get("PYTHONPATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    tmp = tempfile.mkdtemp()
    ix = os.path.join(tmp, "index.sqlite")


    def sh(*a, **kw):
        return subprocess.run(a, cwd=repo, env=env, capture_output=True, text=True, **kw)


    commits = sh("git", "rev-list", "--first-parent", "HEAD").stdout.split()[back::every][:n][::-1]
    rows, before = [], None
    for i, c in enumerate(commits):
        p = sh("git", "checkout", "-q", "--force", c)
        if p.returncode:
            print("skipped", c[:10], p.stderr[:200])
            continue
        plan, rec = os.path.join(tmp, "plan.json"), os.path.join(tmp, "rec")
        row = {"commit": c[:12], "files": len(sh("git", "diff", "--name-only", c + "~1", c).stdout.split())}
        if before is not None:
            for model in ("module", "names"):
                t = time.time()
                q = sh(sys.executable, "-m", "dyetb", "select", "--index", ix, "--base", "HEAD~1", "--model", model, "--env", "current", "--json", plan + model)
                row[model + "_plan_s"] = round(time.time() - t, 2)
                if not os.path.exists(plan + model):
                    row["plan_error"] = (q.stdout + q.stderr)[-600:]
        shutil.rmtree(rec, ignore_errors=True)
        t = time.time()
        r = sh(sys.executable, "-m", "dyetb", "record", "--out", rec, "--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra)
        row["suite_s"], row["exit"] = round(time.time() - t, 1), r.returncode
        now = outcomes(rec)
        row["tests"], row["failing"] = len(now), sum(o in BAD for o in now.values())
        if not now:
            row["output"] = r.stdout[-500:] + r.stderr[-300:]
        if before is not None:
            fresh = {t for t, o in now.items() if o in BAD and before.get(t) not in BAD}
            row["new_failures"] = len(fresh)
            for model in ("module", "names"):
                if not os.path.exists(plan + model):
                    continue
                with open(plan + model) as fh:
                    d = json.load(fh)
                skip = set(d["skip"])
                row[model] = {"skipped": len(skip & now.keys()), "share": round(len(skip & now.keys()) / max(1, len(now)), 3),
                              "missed": sorted(fresh & skip)[:20], "stale_red": len({t for t in skip if now.get(t) in BAD}),
                              "codes": d["counts"].get("by_code"), "fallback": d["fallback"],
                              "not_recorded": len(now.keys() - skip - {t["id"] for t in d["run"]["tests"]})}
                os.unlink(plan + model)
        t = time.time()
        sh(sys.executable, "-m", "dyetb", "merge", rec, "--index", ix)
        row["merge_s"] = round(time.time() - t, 2)
        row["record_bytes"] = sum(os.path.getsize(os.path.join(rec, f)) for f in os.listdir(rec)) if os.path.isdir(rec) else 0
        row["index_bytes"] = os.path.getsize(ix) if os.path.exists(ix) else 0
        rows.append(row)
        if now:
            before = now
        with open(out, "w") as fh:
            json.dump(rows, fh, indent=1)
    judged = [r for r in rows if "names" in r]
    print(json.dumps({"repo": os.path.basename(repo), "commits": len(rows), "judged": len(judged), "tests": rows[-1]["tests"] if rows else 0,
                      "new_failures": sum(r["new_failures"] for r in judged),
                      **{m: {"mean_skipped": round(sum(r[m]["share"] for r in judged) / max(1, len(judged)), 3),
                             "commits_with_a_skip": sum(1 for r in judged if r[m]["skipped"]), "missed": sum(len(r[m]["missed"]) for r in judged)}
                         for m in ("module", "names")}, "index_bytes": rows[-1]["index_bytes"] if rows else 0}))
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
