"""Cross-check dyetb's engine against mutmut 3.9 (D-035, condition 1). Runs inside dyetb-tool:1.

Usage: python crosscheck_mutmut.py PROJECT_DIR OUT_DIR --mutate REL [--mutate REL ...] --tests PATH [--tests PATH ...]

PROJECT_DIR is a scratch copy owned by this script (it writes mutmut config into it).

Two comparisons, both on caught / survived:
 A. Every mutmut mutant, judged by dyetb's runner: dyetb selects tests from its own per-test line
    coverage, runs them on the mutated file in its private copy, and applies its own rule
    (caught = a test fails, errors or times out). Compared with mutmut's own status.
 B. dyetb's own breaks (one per line, as `dyetb check --all` makes them) that mutmut also makes:
    the same mutated module, compared by syntax tree. Compared with mutmut's status.
Every disagreement is written out with both sides' details for investigation.
"""
import argparse
import ast
import difflib
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, "/opt/dyetb-tool")
from dyetb.check import judge, per_break_timeout  # noqa: E402
from dyetb.covmap import build as build_map  # noqa: E402
from dyetb.filter_rules import Filter  # noqa: E402
from dyetb.mutants import FileModel  # noqa: E402
from dyetb.workspace import Workspace  # noqa: E402

MUTMUT_TO = {"killed": "caught", "survived": "survived", "timeout": "caught", "no tests": "no tests",
             "suspicious": "suspicious", "skipped": "skipped", "segfault": "caught",
             "caught by type check": "caught"}


def sh(cmd, cwd, timeout=3600):
    p = subprocess.run(cmd, cwd=cwd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       timeout=timeout, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return p.returncode, p.stdout


def ast_key(text):
    try:
        return ast.dump(ast.parse(text))
    except SyntaxError:
        return None


def changed_orig_lines(orig, mutated):
    out = set()
    sm = difflib.SequenceMatcher(a=orig.splitlines(), b=mutated.splitlines(), autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            out.update(range(i1 + 1, max(i2, i1 + 1) + 1))
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("out")
    ap.add_argument("--mutate", action="append", required=True)
    ap.add_argument("--tests", action="append", required=True)
    ap.add_argument("--source", action="append", required=True, help="mutmut source_paths (copied whole)")
    a = ap.parse_args()
    proj, out = os.path.abspath(a.project), os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)

    # ---- mutmut ----------------------------------------------------------------------------
    cfg = "\n[tool.mutmut]\nsource_paths = %s\nonly_mutate = %s\npytest_add_cli_args_test_selection = %s\n" % (
        json.dumps(a.source), json.dumps(a.mutate), json.dumps(a.tests))
    pp = os.path.join(proj, "pyproject.toml")
    with open(pp, "a") as fh:
        fh.write(cfg)
    rc, log = sh("mutmut run --max-children 2", proj)
    open(os.path.join(out, "mutmut-run.log"), "w").write(log[-20000:])
    rc2, res = sh("mutmut results --all true", proj)
    open(os.path.join(out, "mutmut-results.txt"), "w").write(res)
    status = {}
    for line in res.splitlines():
        m = re.match(r"\s*([\w.]+__mutmut_\d+):\s*(.+?)\s*$", line)
        if m:
            status[m.group(1)] = m.group(2)
    if not status or all(v == "not checked" for v in status.values()):
        print("mutmut did not check any mutant; see mutmut-run.log", file=sys.stderr)
        return 2

    originals = {}
    for rel in a.mutate:
        with open(os.path.join(proj, rel)) as fh:
            originals[rel] = fh.read()
    mutated = {}
    for name in sorted(status):
        rc, txt = sh("mutmut apply %s" % name, proj)
        changed = None
        for rel, orig in originals.items():
            with open(os.path.join(proj, rel)) as fh:
                now = fh.read()
            if now != orig:
                changed = (rel, now)
                with open(os.path.join(proj, rel), "w") as fh:
                    fh.write(orig)
        mutated[name] = changed

    # ---- dyetb runner on the same project (mutmut's dir and config are ignored by the copy) ----
    ws = Workspace(proj)
    try:
        cmap = build_map(ws, a.mutate, files=a.tests)
        server = ws.start_server(cmap.run.modules)   # fast path (D-037): fork server, fastest first, stop at first
        order = lambda ts: sorted(ts, key=lambda t: (cmap.clean.get(t, {}).get("duration", 0.0), t))
        comp_a = []
        for name in sorted(status):
            mm = MUTMUT_TO.get(status[name], status[name])
            if mutated[name] is None:
                comp_a.append({"mutant": name, "mutmut": status[name], "dyetb": "could not apply", "agree": False})
                continue
            rel, text = mutated[name]
            m = FileModel(rel, originals[rel])
            lines = changed_orig_lines(originals[rel], text)
            tests = set()
            for ln in lines:
                sl = m.stmt_start(ln)
                if sl:
                    tests |= cmap.tests_for(rel, sl)
            passing = cmap.passing(tests)
            if not passing:
                tv, killers, how, wall = "no tests", [], "", 0.0
            else:
                with ws.swap(rel, text):
                    run = ws.run_pytest(nodeids=order(passing), timeout=per_break_timeout(passing, cmap),
                                        stop_first=True, ordered=True)
                tv, killers, how = judge(run, passing)
                wall = run.wall
            diff = "".join(difflib.unified_diff(originals[rel].splitlines(True), text.splitlines(True), n=0))
            agree = (tv == mm) or (tv == "no tests" and mm in ("no tests", "survived"))
            comp_a.append({"mutant": name, "file": rel, "lines": lines, "mutmut": status[name], "dyetb": tv,
                           "dyetb_how": how, "dyetb_tests": passing, "dyetb_caught_by": killers, "agree": agree,
                           "diff": diff, "wall_s": round(wall, 2)})

        # ---- B: dyetb's own breaks that mutmut also makes -----------------------------------
        by_tree = {}
        for name, mt in mutated.items():
            if mt:
                by_tree.setdefault((mt[0], ast_key(mt[1])), []).append(name)
        comp_b = []
        for rel in a.mutate:
            m = FileModel(rel, originals[rel], Filter())
            covered = cmap.covered_lines(rel)
            for ln in range(1, originals[rel].count("\n") + 2):
                node = m.stmt_at(ln)
                if node is None:
                    continue
                tests = cmap.passing(cmap.tests_for(rel, node.lineno))
                if not tests:
                    continue
                b, why = m.break_for_line(ln, covered)
                if b is None:
                    continue
                text = m.apply(b)
                names = by_tree.get((rel, ast_key(text)), [])
                with ws.swap(rel, text):
                    run = ws.run_pytest(nodeids=order(tests), timeout=per_break_timeout(tests, cmap),
                                        stop_first=True, ordered=True)
                tv, killers, how = judge(run, tests)
                row = {"line": ln, "file": rel, "break": b.describe(), "operator": b.operator, "dyetb": tv,
                       "dyetb_caught_by": killers, "mutmut_same": names,
                       "mutmut": [status[n] for n in names]}
                if names:
                    row["agree"] = all(MUTMUT_TO.get(status[n], status[n]) == tv for n in names)
                comp_b.append(row)
    finally:
        ws.close()

    summary = {
        "mutmut_mutants": len(status),
        "mutmut_status_counts": {s: sum(1 for v in status.values() if v == s) for s in sorted(set(status.values()))},
        "A_compared": len(comp_a), "A_agree": sum(1 for r in comp_a if r["agree"]),
        "A_disagree": [r["mutant"] for r in comp_a if not r["agree"]],
        "B_dyetb_breaks": len(comp_b), "B_also_made_by_mutmut": sum(1 for r in comp_b if r["mutmut_same"]),
        "B_agree": sum(1 for r in comp_b if r.get("agree")),
        "B_disagree": [r for r in comp_b if r["mutmut_same"] and not r["agree"]],
        "engine": {"fork_server": server, "stop_first": True, "fastest_first": True},
        "map_tests": len(cmap.clean), "map_not_passing": sorted(n for n, r in cmap.clean.items() if r["outcome"] != "passed"),
    }
    json.dump({"summary": summary, "A": comp_a, "B": comp_b}, open(os.path.join(out, "crosscheck.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
