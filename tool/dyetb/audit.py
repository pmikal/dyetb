"""`dyetb audit`: the whole suite, within a budget.

Findings only, never a score: no percentage, ratio or grade appears in the report (Google found
whole-codebase scoring not actionable: TSE §2, SEIP §2.2). Each of the six lines shows at most ten
findings. Files are visited most recently changed first, so the code someone is working on is
looked at first; the report says how far down that order the budget reached.

Lines, in this order:
 1. Code no test would notice breaking: Google-style breaks, one per line (TSE §4.1), on lines
    that reliable tests run.
 2. Code that only looks tested: a function's body replaced by a default value and nothing fails
    (Vera-Perez et al. §2.2, Table 1, exclusions §3.3).
 3. Tests that catch nothing, or only what another test catches, among the breaks tried in 1 and 2
    (every judging test is run on every break, so the record is complete).
 4. Flaky tests: the result changes across three identical runs (plus tests set aside during the
    breaks).
 5. Tests that need the outside world, and the lines that run only when the outside world is
    reachable. The isolation instrument (dyetb_isolation), unchanged.
 6. Cost: the slowest tests and time spent sleeping.
Zero setup: dyetb finds the test command (pytest with the repo's own configuration) and the code
to measure by itself.
"""
import ast
import hashlib
import json
import os
import random
import subprocess
import sys
import time

from . import FOOTER, __version__, engine, gitdiff
from .check import BUDGET, JUDGED, NOTHING_JUDGED, load_config, n_, package_root, screen_tests
from .imports import ImportGraph
from .mapping import Progress
from .covmap import read_lines
from .filter_rules import Filter
from .mutants import FileModel, extreme_variants
from .workspace import Workspace, keep_note, note_crash

MAX_SHOWN = 10
TRACE_RUNS = 3
SKIP_TOP = {"tests", "test", "testing", "docs", "doc", "examples", "example", "scripts", "build", "dist",
            "venv", "node_modules", "benchmarks", "bench", "site-packages"}
SKIP_FILES = {"setup.py", "conftest.py", "noxfile.py", "fabfile.py", "manage.py"}


def isolation_dir():
    env = os.environ.get("DYETB_ISOLATION")
    if env:
        return env
    # the in-process instrument ships next to the package, as dyetb_isolation
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_sources(root):
    """Code to measure: top-level packages and modules that are not tests (src/ layout too)."""
    out = []
    for base in ("src", ""):
        d = os.path.join(root, base) if base else root
        if not os.path.isdir(d) or (base == "" and out):
            continue
        for name in sorted(os.listdir(d)):
            p = os.path.join(d, name)
            rel = os.path.relpath(p, root)
            if name.startswith((".", "_")) or name.lower() in SKIP_TOP:
                continue
            if os.path.isdir(p) and os.path.exists(os.path.join(p, "__init__.py")):
                out.append(rel)
            elif name.endswith(".py") and name not in SKIP_FILES and not gitdiff.is_test_path(rel):
                out.append(rel[:-3])
    return out


def source_files(root, sources):
    files = []
    for s in sources:
        p = os.path.join(root, s)
        if os.path.isfile(p + ".py"):
            files.append(s + ".py")
            continue
        for d, dirs, fs in os.walk(p):
            dirs[:] = sorted(x for x in dirs if x != "__pycache__")
            for f in sorted(fs):
                rel = os.path.relpath(os.path.join(d, f), root)
                if f.endswith(".py") and not gitdiff.is_test_path(rel):
                    files.append(rel)
    return files


def recency_order(root, files):
    """Most recently changed first: uncommitted changes, then by last commit time; ties by path."""
    when = {}
    if gitdiff.is_repo(root):
        p = subprocess.run(["git", "-C", root, "log", "--relative", "--format=@%ct", "--name-only", "--no-renames"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        t = 0
        for line in p.stdout.splitlines():
            if line.startswith("@"):
                t = int(line[1:])
            elif line and line not in when:
                when[line] = t
        # paths from `root` (a subproject folder too): changed and untracked files
        dirty = subprocess.run(["git", "-C", root, "diff", "--relative", "--name-only", "HEAD"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True).stdout.splitlines()
        dirty += subprocess.run(["git", "-C", root, "ls-files", "--others", "--exclude-standard"], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True).stdout.splitlines()
        for line in dirty:
            if line.strip():
                when[line.strip()] = float("inf")
    else:
        for f in files:
            when[f] = os.path.getmtime(os.path.join(root, f))
    return sorted(files, key=lambda f: (-when.get(f, 0), f))


SAMPLE_SHARE = 0.5      # share of the time left that the test runs of setup may use (dyetb's own choice)
PROBE_SHARE = 0.15      # share of the budget for timing the suite once
RUN_COST = 7            # full-suite runs that setup needs: 3 traced, 1 unplugged, 3 screening


def _seed(root, files):
    head = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True).stdout.strip() if gitdiff.is_repo(root) else ""
    return hashlib.sha256(("dyetb audit sample|" + head + "|" + "|".join(files)).encode()).hexdigest()


def _code_lines(root, files, filt):
    """{rel: number of lines with a statement} (the unit the sample's share is stated in)."""
    out = {}
    for rel in files:
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
        except (SyntaxError, UnicodeDecodeError, ValueError):
            out[rel] = 0
            continue
        out[rel] = len({n.lineno for n in ast.walk(tree) if isinstance(n, ast.stmt)})
    return out


def run_audit(root, budget_s=600.0, json_path=None, out=None, progress_stream=None, quiet=False, sample=None):
    """sample: None = decide from the time a whole-suite run takes; True/False to force."""
    out = out or sys.stdout
    t0 = time.perf_counter()
    deadline = t0 + budget_s
    pg = Progress(t0, progress_stream, quiet)
    left = lambda: deadline - time.perf_counter()
    root = os.path.abspath(root)
    cfg = load_config(root)
    filt = Filter(user_calls=cfg.get("arid_calls", ()), disabled=cfg.get("disable_rules", ()))
    rep = {"tool": "dyetb audit", "version": __version__, "root": root, "footer": FOOTER, "timing": {},
           "budget_s": budget_s, "phases": pg.phases}
    tm = rep["timing"]
    sources = find_sources(root)
    files = source_files(root, sources)
    rep["sources"] = sources
    if not files:
        from .workspace import config_groups
        groups = config_groups(root)
        print("dyetb could not run: found no Python code outside tests in %s%s" % (root, (
            ".\n  It holds subprojects, each its own pytest root (%s).\n"
            "  Fix: audit one subproject at a time, for example `dyetb audit %s`." % (", ".join(groups), groups[0]))
            if groups else ""), file=out)
        return 2
    pg.phase("copying the repo")
    ws = Workspace(root)

    def unfinished(what):
        rep["setup_unfinished"] = what
        rep["exit"] = 3
        tm["total_s"] = round(time.perf_counter() - t0, 2)
        note = keep_note(ws, 3, rep)
        print("dyetb audit: setup did not finish within the %.0f s budget (%s), so no break was tried.\n"
              "  Give more time with --budget (e.g. --budget 30m).\n  %s\n\n%s" % (budget_s, what, note, FOOTER), file=out)
        _write(json_path, rep)
        return 3

    try:
        for rel in files:
            ws.add_import_root(package_root(ws.root, rel))
        roots = ws.roots
        if roots is not None and (len(roots) > 1 or roots[0].path or roots[0].cwd or not roots[0].in_process
                                  or roots[0].pytest_args):
            # the isolation instrument starts its own pytest in the repo root, with no extra arguments
            print("dyetb could not run: dyetb audit (experimental) runs the suite from the repo root with python -m pytest,\n"
                  "  so it cannot use the test roots in %s (%s).\n"
                  "  dyetb check uses them. Fix: audit one subproject at a time, for example `dyetb audit %s`.\n\n%s"
                  % (ws.config.where, "; ".join(r.describe() for r in roots), roots[0].path or ".", FOOTER), file=out)
            keep_note(ws, 2, rep)
            rep["exit"] = 2
            _write(json_path, rep)
            return 2
        groups = [] if roots is not None else ws.config_groups()
        if groups:   # the traced runs are one pytest process, which cannot apply several configurations
            rep["pytest_configurations"] = groups
            print("dyetb could not run: this folder holds subprojects, each its own pytest root (%s).\n"
                  "  dyetb audit runs the suite in one pytest process, which cannot run them each on their own.\n"
                  "  Fix: audit one subproject at a time, for example `dyetb audit %s`.\n\n%s"
                  % (", ".join(groups), groups[0], FOOTER), file=out)
            keep_note(ws, 2, rep)
            rep["exit"] = 2
            _write(json_path, rep)
            return 2

        # ---- how big is the suite, and can every test be run seven times in the budget? --------
        pg.phase("collecting tests")
        t = time.perf_counter()
        col = ws.run_pytest(extra=("--collect-only",), fresh=True, timeout=max(1.0, left()))
        collected = col.collected
        tm["collect_s"] = round(time.perf_counter() - t, 2)
        if col.timed_out:
            return unfinished("collecting the tests")
        pg.phase("timing the suite", "%d tests" % len(collected))
        t = time.perf_counter()
        stream = os.path.join(ws.tmp, "probe.stream")
        # test files in a seeded random order, so the tests that finish in time are a fair
        # sample of the suite; the estimate scales only the time after collection
        probe = ws.run_pytest(fresh=True, timeout=max(1.0, min(left(), PROBE_SHARE * budget_s)), stream=stream,
                              shuffle_files=_seed(root, sorted(collected))[:16])
        done = sum(1 for _ in open(stream)) if os.path.exists(stream) else 0
        start = min(tm["collect_s"], probe.wall)
        whole = probe.wall if not probe.timed_out else start + (probe.wall - start) * len(collected) / max(1, done)
        tm["probe_s"] = round(time.perf_counter() - t, 2)
        rep["probe"] = {"tests_finished": done, "timed_out": probe.timed_out, "probe_s": round(probe.wall, 1),
                        "collect_s": round(start, 1), "order": "test files in a seeded random order",
                        "whole_suite_s": round(whole, 1), "whole_suite_s_is": "measured" if not probe.timed_out else "estimated"}
        need = RUN_COST * whole
        use_sample = (need > SAMPLE_SHARE * left()) if sample is None else sample
        pytest_args, run_files = [], files
        if use_sample:
            # A seeded draw of source files; their tests are the test files that import them
            # (directly, plus conftest). Lines 1-3 cover only the drawn files; lines 4-6 only
            # those tests. The report says what share this is, and claims nothing beyond it.
            graph = ImportGraph(ws.root, sorted({("" if os.path.relpath(p, ws.root) == "." else os.path.relpath(p, ws.root))
                                                 for p in ws.import_roots}))
            seed = _seed(root, files)
            rng = random.Random(int(seed[:16], 16))
            drawn_order = list(files)
            rng.shuffle(drawn_order)
            per_test_s = whole / max(1, len(collected))
            target = max(1, int(SAMPLE_SHARE * left() / RUN_COST / max(per_test_s, 1e-6)))
            by_file = {}
            for n in collected:
                by_file.setdefault(n.split("::", 1)[0], []).append(n)
            chosen, tfiles, ntests = [], set(), 0
            for f in drawn_order:
                narrow, _, _ = graph.select([f])
                add = [x for x in narrow if x not in tfiles]
                n_add = sum(len(by_file.get(x, [])) for x in add)
                if chosen and ntests + n_add > target:
                    continue
                chosen.append(f)
                tfiles |= set(add)
                ntests += n_add
                if ntests >= target:
                    break
            run_files = sorted(chosen)
            pytest_args = sorted(tfiles)
            cl = _code_lines(root, files, filt)
            rep["sample"] = {"forced": sample is True, "seed": seed[:16], "how": "seeded draw of source files; their tests = test files that import them",
                             "source_files": len(run_files), "source_files_all": len(files),
                             "lines_with_code": sum(cl[f] for f in run_files), "lines_with_code_all": sum(cl.values()),
                             "tests": ntests, "tests_all": len(collected), "test_files": len(pytest_args)}
            pg.note("sampling: %d of %d source files, %d of %d tests" % (len(run_files), len(files), ntests, len(collected)))
            if not pytest_args:
                return unfinished("no test file imports the drawn source files")
        else:
            rep["sample"] = None
        pa = os.path.join(ws.tmp, "isolation")
        env = ws.env()
        env["PYTHONPATH"] = isolation_dir() + os.pathsep + env["PYTHONPATH"]
        env["COVERAGE_CORE"] = "ctrace"   # per-test contexts need the C tracer (see plugin.py)

        def isolate(label, mode, runs):
            cmd = [sys.executable, "-m", "dyetb_isolation", "run", "--repo", ws.root, "--out", pa, "--label", label,
                   "--mode", mode, "--runs", str(runs), "--timeout", str(int(max(1, left())))]
            for s_ in sources:
                cmd += ["--cov-source", s_]
            if pytest_args:
                cmd += ["--"] + pytest_args
            log = os.path.join(ws.logs, "isolation-%s.log" % label)      # its whole output, kept for diagnosis
            try:
                p = subprocess.run(cmd, cwd=ws.root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, timeout=max(1, left()))
            except subprocess.TimeoutExpired as e:
                with open(log, "w") as fh:
                    fh.write("timed out\n" + ((e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")))
                return None
            with open(log, "w") as fh:
                fh.write("%s\nexit %s\n\n%s" % (" ".join(cmd), p.returncode, p.stdout))
            path = os.path.join(pa, label, "summary.json")
            if not os.path.exists(path):
                if left() <= 1 or "Timeout" in p.stdout:
                    return None
                raise RuntimeError("the isolation instrument did not run (%s mode, exit %s); its output is in %s"
                                   % (mode, p.returncode, log))
            with open(path) as fh:
                return json.load(fh)

        # Runs 1-3: three identical runs with the isolation instrument in trace mode (lines 4, 5, 6),
        # each with per-test coverage (the line map for 1-3).
        pg.phase("three traced runs (isolation instrument)")
        t = time.perf_counter()
        trace = isolate("allowed", "trace", TRACE_RUNS)
        tm["three_runs_s"] = round(time.perf_counter() - t, 2)
        if trace is None:
            return unfinished("the three traced runs")
        pg.phase("one run with the outside world unplugged")
        t = time.perf_counter()
        block = isolate("block", "block", 1)
        tm["unplugged_run_s"] = round(time.perf_counter() - t, 2)
        if block is None:
            return unfinished("the unplugged run")
        sys.path.insert(0, isolation_dir())
        from dyetb_isolation.cli import compare
        cmpr = compare(os.path.join(pa, "allowed"), os.path.join(pa, "block"))
        tests = trace["tests"]
        stable = {n for n, x in tests.items() if x["outcomes"].count("passed") == TRACE_RUNS}
        flaky = {n: x["outcomes"] for n, x in tests.items() if x["result_changed"]}

        # Line map: a test runs a line only if it ran it in all three runs, so a line a test reaches only sometimes is not judged by it.
        lines = None
        reached_any = set()    # tests that ran any measured line in any of the three runs
        for i in range(1, TRACE_RUNS + 1):
            got, _, _ = read_lines(ws, os.path.join(pa, "allowed", "run%d" % i, "coverage.sqlite"), run_files)
            reached_any |= {t for per in got.values() for ts in per.values() for t in ts}
            if lines is None:
                lines = got
            else:
                for rel in list(lines):
                    for ln in list(lines[rel]):
                        keep = lines[rel][ln] & got.get(rel, {}).get(ln, set())
                        if keep:
                            lines[rel][ln] = keep
                        else:
                            del lines[rel][ln]
        lines = lines or {}
        dur = {n: x.get("duration_s_median", 0.0) for n, x in tests.items()}
        startup = max(0.0, (sum(c["wall_s"] for c in json.load(open(os.path.join(pa, "allowed", "config.json")))["commands"]) / TRACE_RUNS)
                      - sum(dur.values()))
        timeout_for = lambda ts: max(5.0, 10.0 * (sum(dur.get(x, 0.0) for x in ts) + startup))

        # Screening, as in check: every test that would judge a break is run three
        # more times with dyetb's own runner; one that does not pass every time is set aside.
        pg.phase("screening for flaky tests")
        t = time.perf_counter()
        set_aside, line_aside = {}, {}     # line_aside: (file, line) -> tests set aside while breaking that line
        # every test that ran the measured code in any run is screened, not only those that ran a
        # line in all three: a test whose coverage varies between runs is the likeliest to be flaky
        judges = sorted(t for t in reached_any if t in stable)
        ok, _, _ = screen_tests(ws, judges, set_aside, run_files, lines, deadline, None, pg,
                                startup=startup, durations=dur)
        tm["screening_s"] = round(time.perf_counter() - t, 2)
        if not ok:
            return unfinished("screening for flaky tests")
        stable -= set(set_aside)
        rep["judging_tests"] = len([t for t in judges if t not in set_aside])

        # fork server: modules from the collect-only run (never the project's own code)
        rep["fork_server"] = ws.start_server(col.modules)
        pg.phase("breaking")
        files = run_files

        # Lines 1-3: breaks, file by file, most recently changed first.
        order = recency_order(root, files)
        rows, ext_rows, visited = [], [], 0
        considered = set()   # (file, line): a break was tried, or no break exists for the line
        t = time.perf_counter()
        budget_out = False
        for rel in order:
            if time.perf_counter() >= deadline:
                budget_out = True
                break
            try:
                with open(os.path.join(root, rel), encoding="utf-8") as fh:
                    m = FileModel(rel, fh.read(), filt)
            except (SyntaxError, UnicodeDecodeError, ValueError):
                visited += 1
                continue
            per = lines.get(rel, {})
            judged = lambda ts: sorted((x for x in ts if x in stable), key=lambda x: (dur.get(x, 0.0), x))
            # line 2 first in each file: few variants per function
            for fn in [n for n in ast.walk(m.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                body_lines = {ln for ln in range(fn.body[0].lineno, fn.end_lineno + 1)} if fn.body else set()
                js = judged(set().union(*[per.get(ln, set()) for ln in body_lines]) if body_lines else set())
                if not js:
                    continue
                variants = extreme_variants(m, fn)
                if not variants:
                    continue
                res = []
                for b in variants:
                    if time.perf_counter() >= deadline:
                        break
                    x = engine.run_break(ws, rel, m.apply(b), js, set_aside, timeout_for, stop_first=False, deadline=deadline,
                                         line_aside=line_aside, line_key=(rel, "def", fn.lineno))
                    if x["status"] == engine.NOT_TRIED:     # cut short by the budget
                        budget_out = True
                        break
                    for t_ in x.get("aside_here") or []:     # set aside for every line of the function they run
                        for ln_ in body_lines:
                            if t_ in per.get(ln_, ()):
                                line_aside.setdefault((rel, ln_), set()).add(t_)
                    res.append({**b.to_dict(), "description": b.describe(), **x})
                    rows.append(res[-1])
                    if x["status"] == "caught":
                        break      # one caught variant makes the function "required" (VP §5)
                if res and len(res) == len(variants):
                    ext_rows.append({"file": rel, "func": m.enclosing_func(fn.body[0]), "line": fn.lineno,
                                     "variants": [y["description"] for y in res],
                                     "status": "only looks tested" if all(y["status"] in ("survived", "unstable") for y in res)
                                     else "tested" if any(y["status"] == "caught" for y in res)
                                     else "not judged",     # an unreliable test, or only set-aside ones
                                     "unstable": any(y["status"] == "unstable" for y in res),
                                     "tests": len(js)})
            # line 1: one break per reached line
            covered = set(per)
            for ln in sorted(per):
                if time.perf_counter() >= deadline:
                    break
                node = m.stmt_at(ln)
                if node is None or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)):
                    considered.add((rel, ln))
                    continue
                js = judged(per.get(node.lineno, set()))
                if not js:
                    considered.add((rel, ln))
                    continue
                b, why = m.break_for_line(ln, covered)
                if b is None:
                    considered.add((rel, ln))
                    continue
                x = engine.run_break(ws, rel, m.apply(b), js, set_aside, timeout_for, stop_first=False, deadline=deadline,
                                     line_aside=line_aside, line_key=(rel, node.lineno))
                if x["status"] == engine.NOT_TRIED:     # cut short by the budget
                    budget_out = True
                    break
                rows.append({**b.to_dict(), "description": b.describe(), **x})
                if x["status"] != engine.UNRELIABLE:      # not judged, so not "tried" for line 3
                    considered.add((rel, ln))
            visited += 1
        tm["breaking_s"] = round(time.perf_counter() - t, 2)
        tm["total_s"] = round(time.perf_counter() - t0, 2)

        # line 3: who catches what, among the breaks tried
        ran, caught = {}, {}
        for x in rows:
            if x["status"] not in ("caught", "survived", "unstable"):
                continue
            for tname, o in x["results"].items():
                if tname in set_aside:
                    continue
                ran.setdefault(tname, set()).add(x["id"])
                if x["status"] == "caught" and o in engine.CAUGHT:
                    caught.setdefault(tname, set()).add(x["id"])
        # a test is judged only if every line it runs was tried (or has no break);
        # otherwise a break on a line not tried might be one only it catches
        runs_lines = {}
        for rel, per_ in lines.items():
            for ln, ts in per_.items():
                for tn in ts:
                    runs_lines.setdefault(tn, set()).add((rel, ln))
        judgeable = {tn for tn in ran if runs_lines.get(tn, set()) <= considered}
        not_judged = sorted(tn for tn in ran if tn not in judgeable)
        nothing = sorted(tn for tn in judgeable if not caught.get(tn))
        # identical catch sets form one group; a test whose catches are a strict subset of another's
        # is listed with that other test
        groups = {}
        for tn, ks in caught.items():
            if tn in judgeable:
                groups.setdefault(frozenset(ks), []).append(tn)
        same = [sorted(v) for v in groups.values() if len(v) > 1]
        repeats = []
        for ks, members in sorted(groups.items(), key=lambda kv: sorted(kv[1])[0]):
            other = next((o for o in sorted(caught) if o not in members and (ks < caught[o] or (ks == caught[o] and o not in judgeable))), None)
            if other is not None:
                for tn in members:
                    repeats.append({"test": tn, "covered_by": other, "breaks": len(ks)})
        first_file = {}
        for rank, rel in enumerate(order):
            for ln, ts in lines.get(rel, {}).items():
                for tn in ts:
                    first_file.setdefault(tn, rank)
        by_recency = lambda tn: (first_file.get(tn, 10 ** 6), tn)

        survivors = [x for x in rows if x["operator"] != "EXT" and x["status"] in ("survived", "unstable")]
        rep.update({
            "order": {"files": len(order), "visited": visited, "budget_ran_out": budget_out},
            "line1": survivors, "line2": [e for e in ext_rows if e["status"] == "only looks tested"],
            "line2_tried": len(ext_rows),
            "line3": {"nothing": sorted(nothing, key=by_recency), "repeats": sorted(repeats, key=lambda r: by_recency(r["test"])),
                      "same": sorted((sorted(g, key=by_recency) for g in same), key=lambda g: by_recency(g[0])),
                      "breaks_tried": len(rows), "not_judged": not_judged},
            "line4": {"changed_in_three_runs": flaky, "set_aside": set_aside},
            "line5": {"leaving": sorted((n for n, x in tests.items() if x.get("leaves_process")), key=by_recency),
                      "kinds": {n: x["leave_kinds"] for n, x in tests.items() if x.get("leaves_process")},
                      "lines_lost": cmpr.get("lines_lost", {}), "lines_lost_count": cmpr.get("lines_lost_count"),
                      "newly_failing": cmpr.get("pass_in_allowed_fail_in_block", [])},
            "line6": {"slowest": sorted(((n, dur[n]) for n in dur), key=lambda kv: -kv[1])[:MAX_SHOWN],
                      "sleeping": sorted(((n, x.get("sleep_seconds_median", 0.0)) for n, x in tests.items()
                                          if x.get("sleep_seconds_median", 0.0) > 0), key=lambda kv: -kv[1])[:MAX_SHOWN],
                      "test_time_s": round(sum(dur.values()), 2), "tests": len(dur),
                      "sleeping_tests": sum(1 for x in tests.values() if x.get("sleep_seconds_median", 0.0) > 0),
                      "sleep_time_s": round(sum(x.get("sleep_seconds_median", 0.0) for x in tests.values()), 2)},
            "not_judged_unreliable": [{k: x.get(k) for k in ("file", "line", "func", "description", "unreliable_tests", "aside_cap")}
                                      for x in rows if x["status"] == engine.UNRELIABLE],
            "breaks": rows, "tests": len(tests),
            "lines_tried": len({(x["file"], x["line"]) for x in rows if x["operator"] != "EXT"}),
        })
        code = 0
        if not any(x["status"] in JUDGED for x in rows):    # never a pass when nothing was judged
            code = BUDGET if budget_out or time.perf_counter() >= deadline else NOTHING_JUDGED
            rep["nothing_judged"] = ("the budget ran out before the first break" if code == BUDGET
                                     else "no line the tests run has a break a passing test can judge")
        rep["exit"] = code
        note = keep_note(ws, code, rep)
        _print(rep, lambda *a: print(*a, file=out))
        if note:
            print(note, file=out)
        _write(json_path, rep)
        return code
    except Exception as e:     # keep the logs and note the crash before re-raising
        note_crash(ws, e)
        raise
    finally:
        ws.close()


def _write(json_path, rep):
    if json_path:
        os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
        with open(json_path, "w") as fh:
            json.dump(rep, fh, indent=1, sort_keys=True, default=str)


def _ranges(lines):
    from .check import _ranges as r
    return r(lines)


OP_RANK = {"ROR": 0, "LCR": 1, "UOI": 2, "AOR": 3, "SBR": 4}


def _telling(x):
    """Which changes say most about a function: a flipped condition or connector
    first, then arithmetic, then a removed statement (a removed raise or assignment before others)."""
    sbr = 0 if x["operator"] != "SBR" else (0 if x["before"].lstrip().startswith(("raise", "if ", "for ", "while ")) else
                                            1 if "=" in x["before"].split("(")[0] else 2)
    return (OP_RANK.get(x["operator"], 5), sbr, x["line"])


def group_line1(rows):
    """One entry per function: its changes no test noticed, the most telling first."""
    groups, order = {}, []
    for x in rows:
        k = (x["file"], x["func"])
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(x)
    return [{"file": f, "func": fn, "count": len(groups[(f, fn)]),
             "first_line": min(y["line"] for y in groups[(f, fn)]),
             "changes": sorted(groups[(f, fn)], key=_telling)} for f, fn in order]


def _print(r, p):
    o = r["order"]
    sm = r.get("sample")
    if sm:
        if sm.get("forced"):
            p("dyetb audit: a sample (--sample was given).")
        else:
            pr = r["probe"]
            p("dyetb audit: a sample. One run of the whole suite (%d tests) takes about %.0f s (%s%s)."
              % (sm["tests_all"], pr["whole_suite_s"], pr["whole_suite_s_is"],
                 ", from the %d tests that finished in a %.0f s timing run with the test files in a seeded random order"
                 % (pr["tests_finished"], pr.get("probe_s", 0)) if pr["timed_out"] else ""))
            p("  Setup needs %d such runs, more than half the budget." % RUN_COST)
        p("  So %s of %d %s drawn by a seeded draw (seed %s): %d of %d lines with code."
          % (n_(sm["source_files"], "source file"), sm["source_files_all"], "was" if sm["source_files"] == 1 else "were",
             sm["seed"], sm["lines_with_code"], sm["lines_with_code_all"]))
        p("  Their tests: %d of %d tests (%s that %s them). Nothing here is about the rest."
          % (sm["tests"], sm["tests_all"], n_(sm["test_files"], "test file"), "imports" if sm["test_files"] == 1 else "import"))
    p("dyetb audit: %s; %d of %d source files visited, most recently changed first%s"
      % (n_(r["tests"], "test"), o["visited"], o["files"], " (the budget ran out)" if o["budget_ran_out"] else ""))
    if r.get("judging_tests") is not None:
        p("  %d of these tests run the code audited and passed in every run; only they judge the breaks" % r["judging_tests"])
    p("  breaks were tried on %s" % n_(r.get("lines_tried", 0), "line"))
    if r.get("nothing_judged"):
        p("  No break was tried (%s), so lines 1 to 3 above measured nothing. This is not a pass (exit %d)."
          % (r["nothing_judged"], r["exit"]))
    p("")

    def more(items, fmt="   ... %d more in the JSON report"):
        """A list cut by the display cap says how many it hid."""
        if len(items) > MAX_SHOWN:
            p(fmt % (len(items) - MAX_SHOWN))

    def head(n, title, items):
        p("%d. %s" % (n, title))
        if not items:
            p("   Not measured: no break was tried." if n <= 3 and r.get("nothing_judged") else "   None found.")
        return items[:MAX_SHOWN]

    g1 = group_line1(r["line1"])
    for gx in head(1, "Code no test would notice breaking", g1):
        p("   %s: %s(), %s no test noticed:" % (gx["file"], gx["func"], n_(gx["count"], "change")))
        for x in gx["changes"][:3]:
            lab = "   [tests notice this only in some runs]" if x["status"] == "unstable" else ""
            p("      line %d: %s%s" % (x["line"], x["description"], lab))
        if gx["count"] > 3:
            p("      and %d more" % (gx["count"] - 3))
    if len(g1) > MAX_SHOWN:
        p("   ... %d more functions in the JSON report" % (len(g1) - MAX_SHOWN))
    nju = r.get("not_judged_unreliable") or []
    if nju:     # never under "no test noticed": an unreliable test proves nothing
        p("   Not judged, a test that runs the line is unreliable (it caught the break, then failed on unchanged code):")
        for x in nju[:MAX_SHOWN]:
            ts = x.get("unreliable_tests") or []
            p("      %s:%d %s(): %s; unreliable: %s%s%s" % (x["file"], x["line"], x["func"], x["description"], ", ".join(ts[:3]),
                                                       " and %d more" % (len(ts) - 3) if len(ts) > 3 else "",
                                                       "; stopped after %d set aside" % x["aside_cap"] if x.get("aside_cap") else ""))
        more(nju, "      ... %d more in the JSON report")
    p("")
    for x in head(2, "Code that only looks tested (its body replaced, and no test failed)", r["line2"]):
        p("   %s:%d %s(): %s; %s it%s" % (x["file"], x["line"], x["func"], "; ".join(x["variants"]),
                                       "1 test runs" if x["tests"] == 1 else "%d tests run" % x["tests"],
                                                 "   [tests notice this only in some runs]" if x["unstable"] else ""))
    if len(r["line2"]) > MAX_SHOWN:
        p("   ... %d more in the JSON report" % (len(r["line2"]) - MAX_SHOWN))
    p("")
    l3 = r["line3"]
    items = ([("nothing", t) for t in l3["nothing"]] + [("same", g) for g in l3["same"]]
             + [("repeat", x) for x in l3["repeats"]])
    for kind, x in head(3, "Tests that catch nothing, or only what another test catches (among the %d breaks tried)" % l3["breaks_tried"], items):
        if kind == "nothing":
            p("   %s catches none of the breaks tried in the code it runs" % x)
        elif kind == "same":
            p("   these %d tests catch exactly the same breaks: %s" % (len(x), ", ".join(x)))
        else:
            p("   %s catches only breaks that %s also catches" % (x["test"], x["covered_by"]))
    if len(items) > MAX_SHOWN:
        p("   ... %d more in the JSON report" % (len(items) - MAX_SHOWN))
    nj = len(l3.get("not_judged", []))
    if nj:
        p("   %s could not be judged in this sample: %s lines where no break was tried."
          % (n_(nj, "test"), "it runs" if nj == 1 else "they run"))
    p("")
    l4 = r["line4"]
    items = [(n, "result changed across three identical runs: " + " ".join(v)) for n, v in sorted(l4["changed_in_three_runs"].items())] + \
            [(n, why) for n, why in sorted(l4["set_aside"].items()) if n not in l4["changed_in_three_runs"]]
    for n, why in head(4, "Flaky tests", items):
        p("   %s: %s" % (n, why))
    more(items)
    if any(x["status"] == "unstable" for x in r["line1"]) or any(x.get("unstable") for x in r["line2"]):
        p("   A change marked \"tests notice this only in some runs\" is not a flaky test: the tests pass every time"
          " on unchanged code, and fail only some of the time with that change in place.")
    p("")
    l5 = r["line5"]
    for n in head(5, "Tests that need the outside world", l5["leaving"]):
        p("   %s (%s)" % (n, ", ".join(l5["kinds"].get(n, []))))
    more(l5["leaving"])
    lost = l5["lines_lost"] or {}
    if lost:
        p("   Lines run only when the outside world is reachable:")
        for f, ls in list(sorted(lost.items()))[:MAX_SHOWN]:
            p("     %s: %s %s" % (f, "line" if len(ls) == 1 else "lines", _ranges(ls)))
        more(lost, "     ... %d more files in the JSON report")
    for n in l5["newly_failing"][:MAX_SHOWN]:
        p("   %s fails when the outside world is unplugged" % n)
    more(l5["newly_failing"], "   ... %d more tests that fail when the outside world is unplugged, in the JSON report")
    p("")
    l6 = r["line6"]
    p("6. Cost: %.1f s of test time in all, %.1f s of it sleeping" % (l6["test_time_s"], l6["sleep_time_s"]))
    if l6.get("tests") is not None and l6["tests"] > len(l6["slowest"]):
        p("   The %d slowest of %d tests:" % (len(l6["slowest"]), l6["tests"]))
    for n, d in l6["slowest"][:MAX_SHOWN]:
        p("   %s: %.2f s" % (n, d))
    if l6["sleeping"]:
        n_sl = l6.get("sleeping_tests", len(l6["sleeping"]))
        p("   Sleeping%s:" % ((" (the %d that sleep longest, of %d)" % (len(l6["sleeping"]), n_sl)) if n_sl > len(l6["sleeping"]) else ""))
        for n, d in l6["sleeping"][:MAX_SHOWN]:
            p("   %s: %.2f s asleep" % (n, d))
    p("")
    p(r["footer"])
