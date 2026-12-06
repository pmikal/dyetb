"""Thin CLI for the Part A instrument.

  python -m dyetb_parta run       --repo DIR --out DIR --label NAME --mode trace|block [options] [-- pytest args]
  python -m dyetb_parta summarize DIR/LABEL --cov-source PKG ...
  python -m dyetb_parta compare   DIR/ALLOWED DIR/BLOCKED

`run` runs pytest N times (default 3) with the plugin, then summarizes.
Pass rule (SPEC 5.2): a test counts as passing if it passes in at least 2 of 3 runs.
Coverage (SPEC 5.2): lines from tests that count as passing, taken from the runs in
which they passed, plus lines run outside any test (imports at collection).
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pass_threshold(runs):
    return min(2, runs)


def cmd_run(a, pytest_args):
    label_dir = os.path.join(os.path.abspath(a.out), a.label)
    os.makedirs(label_dir, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = HERE + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cfg = {"repo": os.path.abspath(a.repo), "mode": a.mode, "runs": a.runs, "sleep_raise": a.sleep_raise,
           "block_inproc_db": a.block_inproc_db, "services": a.service, "cov_source": a.cov_source,
           "ci_labels": a.ci_exclude, "pytest_args": pytest_args, "commands": []}
    for i in range(1, a.runs + 1):
        rd = os.path.join(label_dir, "run%d" % i)
        os.makedirs(rd, exist_ok=True)
        cmd = [sys.executable, "-m", "pytest", "-p", "dyetb_parta.plugin", "-p", "no:cacheprovider", "-q",
               "--dyetb-mode", a.mode, "--dyetb-out", os.path.join(rd, "tests.jsonl")]
        if a.cov_source:
            cmd += ["--dyetb-cov-data", os.path.join(rd, "coverage.sqlite")]
            for s in a.cov_source:
                cmd += ["--dyetb-cov-source", s]
        for s in a.service:
            cmd += ["--dyetb-service", s]
        if a.sleep_raise:
            cmd.append("--dyetb-sleep-raise")
        if a.block_inproc_db:
            cmd.append("--dyetb-block-inproc-db")
        if a.ci_exclude:
            cmd += ["--dyetb-ci-exclude", os.path.join(os.path.abspath(a.repo), a.ci_exclude)]
        cmd += pytest_args
        env["DYETB_RUN_INDEX"] = str(i)
        t0 = time.time()
        with open(os.path.join(rd, "pytest.log"), "w") as log:
            p = subprocess.run(cmd, cwd=a.repo, env=env, stdout=log, stderr=subprocess.STDOUT,
                               timeout=a.timeout)
        cfg["commands"].append({"run": i, "cmd": cmd, "exit": p.returncode, "wall_s": round(time.time() - t0, 2)})
        if p.returncode not in (0, 1):  # 0 all passed, 1 some failed; anything else is not a usable run
            raise SystemExit("pytest exit %d in %s; see %s/pytest.log" % (p.returncode, rd, rd))
    with open(os.path.join(label_dir, "config.json"), "w") as fh:
        json.dump(cfg, fh, indent=1)
    s = summarize(label_dir, a.cov_source, cfg["repo"])
    print(json.dumps({k: s[k] for k in ("label_dir", "runs", "counts", "coverage_total")}, indent=1))


def _load_runs(label_dir):
    runs = []
    i = 1
    while os.path.exists(os.path.join(label_dir, "run%d" % i, "tests.jsonl")):
        rd = os.path.join(label_dir, "run%d" % i)
        with open(os.path.join(rd, "tests.jsonl")) as fh:
            tests = {r["nodeid"]: r for r in map(json.loads, fh)}
        with open(os.path.join(rd, "tests.jsonl.meta.json")) as fh:
            meta = json.load(fh)
        cov = os.path.join(rd, "coverage.sqlite")
        runs.append({"dir": rd, "tests": tests, "meta": meta, "cov": cov if os.path.exists(cov) else None})
        i += 1
    return runs


def _source_files(repo, sources):
    files = []
    for s in sources:
        root = os.path.join(repo, s.replace(".", os.sep)) if not os.path.isabs(s) else s
        if os.path.isfile(root + ".py"):
            files.append(os.path.realpath(root + ".py"))
            continue
        for d, _, fs in os.walk(root):
            files += [os.path.realpath(os.path.join(d, f)) for f in fs if f.endswith(".py")]
    return sorted(files)


def _coverage(runs, passing, repo, sources):
    """Covered lines from passing tests only (SPEC 5.2)."""
    import coverage
    from coverage.data import CoverageData
    files = _source_files(repo, sources)
    statements = {}
    cov = coverage.Coverage(data_file=None, config_file=False)
    for f in files:
        _, stmts, _, _, _ = cov.analysis2(f)
        statements[f] = set(stmts)
    covered = {f: set() for f in files}
    contexts_seen = set()
    for r in runs:
        if not r["cov"]:
            continue
        allowed = {""} | {n for n in passing if r["tests"].get(n, {}).get("outcome") == "passed"}
        data = CoverageData(basename=r["cov"])
        data.read()
        for mf in data.measured_files():
            rf = os.path.realpath(mf)
            if rf not in covered:
                continue
            for line, ctxs in data.contexts_by_lineno(mf).items():
                contexts_seen.update(ctxs)
                if any(c in allowed for c in ctxs) and line in statements[rf]:
                    covered[rf].add(line)
    n = sum(len(v) for v in statements.values())
    c = sum(len(v) for v in covered.values())
    per_file = {os.path.relpath(f, repo): {"statements": len(statements[f]), "covered": len(covered[f]),
                                           "covered_lines": sorted(covered[f])} for f in files}
    return {"statements": n, "covered": c, "percent": round(100.0 * c / n, 2) if n else None,
            "files": per_file, "contexts_without_test": "" in contexts_seen}


def summarize(label_dir, cov_sources, repo=None):
    runs = _load_runs(label_dir)
    if repo is None:
        with open(os.path.join(label_dir, "config.json")) as fh:
            repo = json.load(fh)["repo"]
    need = _pass_threshold(len(runs))
    names = sorted(set().union(*[r["tests"] for r in runs])) if runs else []
    tests = {}
    for n in names:
        recs = [r["tests"].get(n) for r in runs]
        present = [x for x in recs if x is not None]
        first = present[0]
        outcomes = [x["outcome"] if x else "missing" for x in recs]
        t = {"label": first.get("label"), "outcomes": outcomes}
        if True:
            passes = outcomes.count("passed")
            ran = [x for x in present if "kinds" in x]
            kinds = sorted(set().union(*[x["kinds"] for x in ran]))
            leave = sorted(set().union(*[x["leave_kinds"] for x in ran]))
            blocked = {}
            for x in ran:
                for k, v in x["blocked"].items():
                    blocked[k] = blocked.get(k, 0) + v
            t.update({
                "passes": passes, "counts_as_passing": passes >= need, "result_changed": len(set(outcomes)) > 1,
                "kinds": kinds, "leaves_process": bool(leave), "leave_kinds": leave, "blocked": blocked,
                "contacted_outside_host": any(x["contacted_outside_host"] for x in ran),
                "loopback_owner_unknown": max(x["loopback_owner_unknown"] for x in ran),
                "loopback_no_listener": max(x.get("loopback_no_listener", 0) for x in ran),
                "leaves_directly": any(x.get("direct", x)["leaves_process"] for x in ran),
                "leaves_via_fixture": any(x.get("via_fixture", {}).get("leaves_process") for x in ran),
                "via_fixtures": sorted(set().union(*[x.get("via_fixture", {}).get("fixtures", []) for x in ran])),
                "duration_s_median": round(statistics.median(x["duration_s"] for x in ran), 4),
                "sleep_seconds_median": round(statistics.median(x["sleep_seconds"] for x in ran), 4),
                "dns_lookups": sorted(set().union(*[x["dns_lookups"] for x in ran])),
            })
        tests[n] = t
    # DEV-007: every test counts. Labels are detail only.
    allt = {n: t for n, t in tests.items() if "passes" in t}
    passing = {n for n, t in allt.items() if t["counts_as_passing"]}
    test_time = sum(t["duration_s_median"] for t in allt.values())
    leaving = [n for n, t in allt.items() if t["leaves_process"]]
    leaving_direct = [n for n, t in allt.items() if t["leaves_directly"]]
    leaving_fixture_only = [n for n, t in allt.items() if t["leaves_via_fixture"] and not t["leaves_directly"]]
    # Without SQLite outside temp (DEV-007): a test whose only leave kind is that one does not count.
    leaving_no_sqlite = [n for n, t in allt.items() if set(t["leave_kinds"]) - {"sqlite_outside_tmp"}]
    leave_time = sum(t["duration_s_median"] for t in allt.values() if t["leaves_process"])
    sleep_time = sum(t["sleep_seconds_median"] for t in allt.values() if not t["leaves_process"])
    labelled = {}
    for n, t in tests.items():
        if t["label"]:
            labelled.setdefault(t["label"], []).append(n)
    unlabelled = [n for n in allt if not allt[n]["label"]]
    share = (lambda k, d: round(k / d, 4) if d else None)
    counts = {
        "tests": len(allt), "counts_as_passing": len(passing),
        "leaving_tests": len(leaving), "leaving_share": share(len(leaving), len(allt)),
        "leaving_directly_tests": len(leaving_direct),
        "leaving_via_fixture_only_tests": len(leaving_fixture_only),
        "leaving_share_without_sqlite_outside_tmp": share(len(leaving_no_sqlite), len(allt)),
        "test_time_s": round(test_time, 3),
        "time_in_leaving_tests_s": round(leave_time, 3), "time_in_real_sleep_s": round(sleep_time, 3),
        "time_lost_s": round(leave_time + sleep_time, 3),
        "time_lost_share": share(leave_time + sleep_time, test_time),
        "result_changed": sorted(n for n, t in allt.items() if t["result_changed"]),
        "loopback_owner_unknown_cases": sum(t["loopback_owner_unknown"] for t in allt.values()),
        "loopback_no_listener_cases": sum(t["loopback_no_listener"] for t in allt.values()),
        # Detail only, feeds no threshold (DEV-007): in a repo that labels non-unit tests,
        # how many of the unlabelled tests leave the process.
        "labelled_tests": sum(len(v) for v in labelled.values()),
        "unlabelled_tests": len(unlabelled),
        "unlabelled_leaving_tests": sum(1 for n in unlabelled if allt[n]["leaves_process"]),
        "unlabelled_leaving_share": share(sum(1 for n in unlabelled if allt[n]["leaves_process"]), len(unlabelled)),
    }
    out = {"label_dir": label_dir, "runs": len(runs), "pass_rule": "passes in >= %d of %d runs" % (need, len(runs)),
           "counts": counts, "labelled_by_reason": labelled,
           "outside_tests": [r["meta"]["outside_tests"]["kinds"] for r in runs],
           "versions": runs[0]["meta"]["versions"] if runs else None, "tests": tests,
           "coverage_total": None}
    if cov_sources and runs:
        out["coverage"] = _coverage(runs, passing, repo, cov_sources)
        out["coverage_total"] = {k: out["coverage"][k] for k in ("statements", "covered", "percent")}
    with open(os.path.join(label_dir, "summary.json"), "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    return out


def compare(allowed_dir, blocked_dir):
    with open(os.path.join(allowed_dir, "summary.json")) as fh:
        al = json.load(fh)
    with open(os.path.join(blocked_dir, "summary.json")) as fh:
        bl = json.load(fh)
    lost, gained = {}, {}
    for f, v in al["coverage"]["files"].items():
        a_lines = set(v["covered_lines"])
        b_lines = set(bl["coverage"]["files"].get(f, {}).get("covered_lines", []))
        if a_lines - b_lines:
            lost[f] = sorted(a_lines - b_lines)
        if b_lines - a_lines:  # e.g. fallback code that runs only when the outside world is blocked
            gained[f] = sorted(b_lines - a_lines)
    drop = round(al["coverage"]["percent"] - bl["coverage"]["percent"], 2)
    newly_failing = sorted(n for n, t in bl["tests"].items()
                           if "passes" in t and not t["counts_as_passing"]
                           and al["tests"].get(n, {}).get("counts_as_passing"))
    return {"allowed_percent": al["coverage"]["percent"], "blocked_percent": bl["coverage"]["percent"],
            "drop_pp": drop, "has_problem": drop >= 20.0,  # DEV-007: same rule for Group 1 and Group 2
            "lines_lost_count": sum(len(v) for v in lost.values()),
            "lines_gained_count": sum(len(v) for v in gained.values()),
            "lines_lost": lost, "lines_gained": gained,
            "pass_in_allowed_fail_in_block": newly_failing}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    pytest_args = []
    if "--" in argv:
        k = argv.index("--")
        argv, pytest_args = argv[:k], argv[k + 1:]
    ap = argparse.ArgumentParser(prog="dyetb_parta")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--repo", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--label", required=True)
    r.add_argument("--mode", choices=["trace", "block"], required=True)
    r.add_argument("--runs", type=int, default=3)
    r.add_argument("--sleep-raise", action="store_true")
    r.add_argument("--block-inproc-db", action="store_true")
    r.add_argument("--service", action="append", default=[])
    r.add_argument("--cov-source", action="append", default=[])
    r.add_argument("--ci-exclude")
    r.add_argument("--timeout", type=int, default=None)
    s = sub.add_parser("summarize")
    s.add_argument("label_dir")
    s.add_argument("--cov-source", action="append", default=[])
    c = sub.add_parser("compare")
    c.add_argument("allowed_dir")
    c.add_argument("blocked_dir")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        cmd_run(a, pytest_args)
    elif a.cmd == "summarize":
        print(json.dumps(summarize(a.label_dir, a.cov_source)["counts"], indent=1))
    else:
        print(json.dumps(compare(a.allowed_dir, a.blocked_dir), indent=1))


if __name__ == "__main__":
    main()
