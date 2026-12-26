"""Merge, size, plan time and memory at a given scale, on a made-up project. Usage: bench_index.py TESTS SHARDS FILES"""
import json
import os
import random
import resource
import subprocess
import sys
import tempfile
import time

tests, shards, files = map(int, sys.argv[1:4])
TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOL)
from dyetb.ti.units import FileUnits  # noqa: E402

d = tempfile.mkdtemp()
rng = random.Random(1)
git = lambda *a: subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
os.makedirs(d + "/src")
os.makedirs(d + "/tests")
units = []
for i in range(files):
    t = "import os\nC = %d\n" % i + "".join("def f%d_%d(x):\n    y = x + %d\n    return y * C\n" % (i, j, j) for j in range(20))
    open(d + "/src/m%d.py" % i, "w").write(t)
    fu = FileUnits(t.encode())
    units += [("src/m%d.py" % i, fu.blob, n, h) for n, h in fu.units.items()]
per = max(1, tests // 40)      # 40 tests per file
for i in range(per):
    open(d + "/tests/test_%d.py" % i, "w").write("def test():\n    pass\n")
git("init", "-q")
git("add", "-A")
git("commit", "-qm", "a")
rev = git("rev-parse", "HEAD")
mod = [i for i, u in enumerate(units) if u[2] == "<module>"]
fn = [i for i, u in enumerate(units) if u[2] != "<module>"]
rec = tempfile.mkdtemp()
common = [rng.sample(fn, 300) for _ in range(30)]          # suites share much: 300 functions of a common path, some own
envd = {"id": "e", "base": "e", "options": [], "python": "3", "platform": "x", "packages_known": True, "vars": {}}
n = 0
for s in range(shards):
    out = [{"k": "head", "format": 1, "contract": "1.0", "started": 1e9 + s, "meta": {"run_id": "r", "rev": rev, "dirty": False, "globals": {}}, "env": envd}]
    paths = {}
    for i, (p, b, nm, h) in enumerate(units):
        if p not in paths:
            paths[p] = len(paths)
            out.append({"k": "file", "i": paths[p], "p": p, "b": b})
        out.append({"k": "unit", "i": i, "f": paths[p], "n": nm, "h": h})
    sid = 0
    for t in range(n, n + tests // shards):
        ids = sorted(set(rng.sample(common[t % 30], 250) + rng.sample(fn, 20)))
        out.append({"k": "set", "i": sid, "u": [b - a for a, b in zip([0] + ids, ids)]})
        out.append({"k": "ctx", "i": sid, "n": "", "s": sid, "d": {}, "e": [], "x": [], "l": []})
        out.append({"k": "test", "n": "tests/test_%d.py::test_%d" % (t // 40 % per, t), "o": "passed", "r": [], "t": 0.1, "c": sid, "w": []})
        sid += 1
    for f in range(per):
        ids = sorted(rng.sample(mod, min(len(mod), 200)))
        out.append({"k": "set", "i": sid, "u": [b - a for a, b in zip([0] + ids, ids)]})
        out.append({"k": "mods", "f": "tests/test_%d.py" % f, "s": sid})
        sid += 1
    out.append({"k": "end", "tests": tests // shards, "collected": tests, "mechanism": "sys.monitoring", "error": None, "ended": 1e9 + s + 60})
    n += tests // shards
    open(rec + "/s%d.jsonl" % s, "w").write("\n".join(json.dumps(x, separators=(",", ":")) for x in out) + "\n")
env = {**os.environ, "PYTHONPATH": TOOL}


def cli(*a):
    t = time.time()
    p = subprocess.run(["/usr/bin/env", sys.executable, "-c", "import resource,sys\nfrom dyetb.cli import main\ntry:\n    c=main(sys.argv[1:])\nexcept SystemExit as e:\n    c=e.code\n"
                        "print('KB',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,file=sys.stderr)\nsys.exit(c)", *a], cwd=d, env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr[-2000:]
    return round(time.time() - t, 1), int(p.stderr.split("KB")[-1]) // 1024, p.stdout


ix = rec + "/i.sqlite"
sizes = sum(os.path.getsize(rec + "/" + f) for f in os.listdir(rec))
res = {"tests": n, "shards": shards, "source_files": files, "units": len(units), "records_mb": round(sizes / 1e6, 1)}
a = cli("merge", rec, "--index", ix)
res["merge_s"], res["merge_mb"], res["index_mb"] = a[0], a[1], round(os.path.getsize(ix) / 1e6, 1)
res["merge_again_s"] = cli("merge", rec, "--index", ix)[0]


def change(name, edits):
    for p, o, w in edits:
        s = open(d + p).read()
        open(d + p, "w").write(s.replace(o, w))
    a = cli("select", "--base", "HEAD", "--index", ix, "--json", rec + "/p.json")
    c = json.load(open(rec + "/p.json"))["counts"]
    res[name] = {"s": a[0], "mb": a[1], "skip": c["skip"], "run": c["run"]}
    git("checkout", "-q", ".")


change("no_change", [])
change("leaf_function", [("/src/m3.py", "x + 7", "x + 8")])
change("constant_in_one_module", [("/src/m3.py", "C = 3", "C = 4")])
change("50_files", [("/src/m%d.py" % i, "x + 7", "x + 8") for i in range(min(50, files))])
print(json.dumps(res))
