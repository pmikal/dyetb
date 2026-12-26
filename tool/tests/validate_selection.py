"""Does conservative selection miss failures? On a real repository: record the full suite, merge, then many times:
write one fault into the source, ask `select` for its plan, run the FULL suite, and compare the tests that fail now
and passed before with the plan. A failure in `skip` is a miss. Misses are run again alone, with and without the
fault, to tell unreliable tests from real misses.
Usage: validate_selection.py REPO SRC_DIR N SEED OUT.json [K/M part] [-- pytest args]"""
import ast
import json
import os
import random
import re
import subprocess
import sys
import time

args = sys.argv[1:]
extra = args[args.index("--") + 1:] if "--" in args else []
args = args[:args.index("--")] if "--" in args else args
repo, src, n, seed, out = os.path.abspath(args[0]), args[1], int(args[2]), args[3], args[4]
EXTRA_OPTS = [x for x in extra if x.startswith("-")]
k, m = map(int, (args[5] if len(args) > 5 else "1/1").split("/"))
TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOL)

env = {**os.environ, "PYTHONPATH": TOOL + os.pathsep + os.environ.get("PYTHONPATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
PY = [sys.executable, "-m"]


def sh(cmd, **kw):
    return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, **kw)


def suite(ids=(), record=False, limit=600):
    res = "/tmp/res-%d.json" % os.getpid()
    if os.path.exists(res):
        os.unlink(res)
    cmd = PY + ["pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly", *(ids or extra), *(EXTRA_OPTS if ids else ())]
    t = time.time()
    try:
        if record:
            p = sh(PY + ["dyetb", "record", "--out", "/tmp/rec-%d" % os.getpid(), "--", *cmd], timeout=limit)
        else:
            p = subprocess.run(cmd[:3] + ["-p", "dyetb.plugin"] + cmd[3:], cwd=repo, env={**env, "DYETB_RESULTS": res}, capture_output=True, text=True, timeout=limit)
    except subprocess.TimeoutExpired:
        return None, time.time() - t
    if record:
        return p, time.time() - t
    try:
        with open(res) as fh:
            return {a: b["outcome"] for a, b in json.load(fh)["tests"].items()}, time.time() - t
    except OSError:
        return {}, time.time() - t


ix = "/tmp/ix-%d.sqlite" % os.getpid()
base, t_plain = suite()
base2, t_plain2 = suite()
p, t_rec = suite(record=True)
sh(PY + ["dyetb", "merge", "/tmp/rec-%d" % os.getpid(), "--index", ix])
stable = {t for t in base if base[t] == base2.get(t)}
rng = random.Random(seed)
sites = []
for d, _, fs in os.walk(os.path.join(repo, src)):
    for f in sorted(fs):
        rel = os.path.relpath(os.path.join(d, f), repo)
        if not f.endswith(".py") or re.search(r"(^|/)(tests?|testing)/|test_|_test\.py|conftest", rel):
            continue
        text = open(os.path.join(repo, rel), encoding="utf-8").read()
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for nd in ast.walk(tree):
            if isinstance(nd, ast.stmt) and nd.lineno == nd.end_lineno or isinstance(nd, (ast.If, ast.While)):
                sites.append((rel, nd.lineno))
sites = sorted(set(sites))
rng.shuffle(sites)
rows, tried = [], 0


def faults(rel, line):
    """Statement faults, not only dyetb's operators: they reach import-time code, headers and class bodies too."""
    text = open(os.path.join(repo, rel), encoding="utf-8").read()
    lines = text.split("\n")
    ln = lines[line - 1]
    ind = ln[:len(ln) - len(ln.lstrip())]
    s = ln.strip()
    c = []
    for a, b in ((r"\bTrue\b", "False"), (r"\bFalse\b", "True"), (r" == ", " != "), (r" != ", " == "), (r"\bnot ", ""), (r" and ", " or "),
                 (r" or ", " and "), (r"\bNone\b", "0"), (r"\b(\d+)\b", lambda q: str(int(q[0]) + 1)), (r" \+ ", " - "), (r" < ", " >= "), (r" > ", " <= "),
                 (r"\"([A-Za-z_][^\"{}\\]*)\"", r'"\1x"'), (r"=([A-Za-z_]\w*)([,)])", r"=None\2")):
        t = re.sub(a, b, ln, count=1)
        if t != ln:
            c.append(t)
    if re.match(r"return\b.+", s):
        c.append(ind + "return None")
    if re.match(r"[\w.]+(\(|\s*=[^=])", s) and s.count("(") == s.count(")"):
        c.append(ind + "pass")
    ok = []
    for t in c:
        new = "\n".join(lines[:line - 1] + [t] + lines[line:])
        try:
            ast.parse(new)
        except SyntaxError:
            continue
        ok.append(new)
    return text, ok


for rel, line in sites[k - 1::m]:
    if len(rows) >= n:
        break
    text, opts = faults(rel, line)
    if not opts:
        continue
    new = rng.choice(opts)
    try:
        with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
            fh.write(new)
        plans = {}
        for model in ("names", "module"):
            pl = "/tmp/plan-%d.json" % os.getpid()
            t0 = time.time()
            sh(PY + ["dyetb", "select", "--index", ix, "--model", model, "--json", pl])
            plans[model] = (json.load(open(pl)), time.time() - t0)
        now, wall = suite(limit=max(60, 6 * t_plain))
        fell = sorted(t for t in stable if base[t] in ("passed", "xfailed") and (now is None or now.get(t) != base[t]))
        lost = not now
        row = {"file": rel, "line": line, "was": text.split("\n")[line - 1].strip()[:100], "is": new.split("\n")[line - 1].strip()[:100],
               "failing": len(fell), "suite_lost": lost}
        ran = {mo: [t for t in fell if t not in set(pn["skip"])] for mo, (pn, _) in plans.items()}
        for model, (pn, t0) in plans.items():
            skip = set(pn["skip"])
            miss = [] if lost and len(skip) < len(base) else [t for t in fell if t in skip]
            if miss and not lost:       # alone, with the fault: does it fail for the fault, or for its neighbours?
                row[model + "_miss_alone"] = {t: (suite([t])[0] or {}).get(t) for t in miss[:3]}
            row[model] = {"skip": len(skip), "run": len(base) - len(skip & set(base)), "missed": miss[:20], "n_missed": len(miss), "false_green": bool(miss) and not ran[model], "s": round(t0, 2)}
        rows.append(row)
    finally:
        with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
            fh.write(text)
det = [r for r in rows if r["failing"]]
res = {"repo": os.path.basename(repo), "tests": len(base), "stable": len(stable), "plain_s": [round(t_plain, 2), round(t_plain2, 2)], "record_s": round(t_rec, 2),
       "index_bytes": os.path.getsize(ix), "faults": len(rows), "faults_that_fail_a_test": len(det),
       **{model: {"false_green_changes": sum(1 for r in det if r[model]["false_green"]), "faults_with_a_miss": sum(1 for r in det if r[model]["n_missed"]), "missed_tests": sum(r[model]["n_missed"] for r in det),
                  "failing_tests": sum(r["failing"] for r in det), "mean_share_skipped": round(sum(r[model]["skip"] for r in rows) / max(1, len(rows)) / max(1, len(base)), 3)}
          for model in ("names", "module")}, "rows": rows}
json.dump(res, open(out, "w"), indent=1)
print(json.dumps({a: b for a, b in res.items() if a != "rows"}))
for r in det:
    if r["names"]["n_missed"]:
        print("MISS", r["file"], r["line"], r["was"], "=>", r["is"], r["names"]["missed"][:3], r.get("names_miss_alone"))
