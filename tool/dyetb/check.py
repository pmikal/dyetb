"""`dyetb check`: break changed code on purpose and show where no test noticed (Google's practice).

Steps (IMPLEMENTATION_NOTES §1):
 1. changed lines against the base (G1)
 2. one instrumented run: which tests run which lines (G2, G3); unreached lines are listed, not broken
 3. per reached changed line, at most one break, arid code filtered before it is made (G4, G5, G9-G16)
 4. run only the tests that reach the line, recording every test's result (G3; E3)
 5. survivors, minus findings marked not useful (G17), capped at 7 x changed files, picked at
    random beyond that (G18), reported in plain words with a CI exit code
"""
import ast
import hashlib
import json
import os
import random
import re
import sys
import time

from . import FOOTER, __version__, budget, engine, gitdiff, indexed, marks, resources
from .engine import CAUGHT, NOT_TRIED, UNRELIABLE, judge  # noqa: F401  (re-exported for keep and the cross-check)
from .covmap import read_lines
from .filter_rules import Filter
from .imports import ImportGraph
from .mapping import Cache, Meter, Progress, map_files, mods_in, mods_out, read_external, run_batches, state_key
from .mutants import FileModel
from .ti.breaks import CLASSES
from .workspace import Workspace, default_jobs, keep_note, note_crash
from .xcache import XCache

# Exit codes (tool/README.md): 0 every break tried was noticed, 1 findings, 2 could not run,
# 3 the budget ran out before setup finished or before the first break, 4 nothing was judged
# (no break was tried for another reason; a check that judged nothing is never reported as a pass).
BUDGET = 3
NOTHING_JUDGED = 4
JUDGED = ("caught", "survived", "unstable")      # a break some test actually judged


def _warm_not_full(wst, n_files):
    """The warm-up ran to its end but some test files have no map entry: say how many, which and why,
    with the same percent cache-status gives (not "complete")."""
    m, ne = wst["map"]["mapped"], wst.get("no_entry") or {}
    left = sorted(ne)
    return ("The warm-up finished, but the coverage map is not complete: %d of %d test files (%d%%) have a map entry. "
            "%d ran in the map without one, so checks map them again each time: %s%s." % (
                m, n_files, _map_pct(m, n_files), len(left),
                "; ".join("%s (%s)" % (f, ne[f]) for f in left[:5]), " and %d more" % (len(left) - 5) if len(left) > 5 else ""))


def _map_pct(done, total):
    """Percent of the test files a finding was checked against, never shown as 100 while some are missing."""
    return 100 if done >= total else min(99, int(100 * done / max(1, total)))


def _cache_state(minfo, cache):
    """How much of the map this check needed was in the cache when it started: complete, partial
    (with percent) or cold; off with --no-cache. Counted in test files (cross-commit cache), else in
    batches of test files (the per-commit cache)."""
    if cache is None or not cache.dir:
        return {"state": "off"}
    xc = bool(minfo.get("cross_commit"))
    total = minfo.get("test_files") if xc else (minfo.get("batches", 0) + (0 if minfo.get("complete") else 1))
    if not isinstance(total, int) or total <= 0:
        return {"state": "not needed", "why": "no test file to map"}
    have = min(minfo.get("from_cache", 0), total)
    unit = "test files" if xc else "batches of test files"
    if have >= total:
        st = {"state": "complete", "percent": 100}
    elif have == 0:
        st = {"state": "cold", "percent": 0}
    else:
        st = {"state": "partial", "percent": max(1, min(99, int(100 * have / total)))}
    return {**st, "mapped_earlier": have, "needed": total, "unit": unit}


def _cache_line(cs, reuse=None):
    """One line for the cache state (every check result has it), and why a stored cache was not reused."""
    line = _cache_line_(cs)
    if reuse and reuse.get("verdict") == "discarded":
        line += " The stored cache was discarded: %s." % "; and ".join(reuse.get("why") or [])
    return line


def _cache_line_(cs):
    s = cs.get("state")
    if s == "off":
        return "Cache: off (--no-cache): everything was mapped in this run."
    if s == "not needed":
        return "Cache: not needed (%s)." % cs.get("why", "no test was run")
    if s is None:
        return "Cache: not known (the budget ended before the coverage map started)."
    what = "%d of the %d %s this change needs were mapped earlier" % (cs["mapped_earlier"], cs["needed"], cs["unit"])
    if s == "complete":
        return "Cache: complete (%s)." % what
    if s == "cold":
        return "Cache: cold (none of the %d %s this change needs was mapped earlier)." % (cs["needed"], cs["unit"])
    return "Cache: partial, %d%% (%s)." % (cs["percent"], what)


def _invalid_line(report):
    """How many of the map entries this run looked up were reused, and for every one that was not, the reason and the
    files that caused it, with the number of entries each (xcache.XCache.invalidation). Said whenever an entry was
    looked up, so no reason is left out."""
    inv = report.get("cache_invalidated") or {}
    n = inv.get("looked_up")
    if not n:
        return None
    ok_ = inv.get("reused", 0)
    head = "Cache: %d of %d map entries looked up were reused (%d%%)." % (ok_, n, int(100 * ok_ / n))
    if ok_ == n:
        return head
    parts = []
    order = ("changed", "key", "new test file", "never mapped", "environment", "entry missing")
    by = inv.get("by_reason") or {}
    for r in sorted(by, key=lambda r: (order.index(r) if r in order else 99, r)):
        b = by[r]
        top = b.get("top") or []
        more = b.get("files", 0) - len(top)
        if r not in ("changed", "key"):        # the test files themselves
            names = ": %s" % ", ".join(t["file"] for t in top[:5]) + (" and %d more" % (b["entries"] - 5) if b["entries"] > 5 else "")
        elif top:
            names = ": %s%s" % (", ".join("%s%s (%d)" % (t["file"], " (deleted)" if t.get("deleted") else "", t["entries"])
                                          for t in top), " and %d more" % more if more > 0 else "")
        else:
            names = ""
        parts.append("%d %s%s" % (b["entries"], b.get("label", r), names))
    return head + " Not reused (%d), by reason (files that caused it, entries each): %s." % (n - ok_, "; ".join(parts))


def _cache_first_line(report):
    """With a cold or partial cache and nothing judged, the first line says so: an empty result then
    is not "no weak tests"."""
    cs = report.get("cache_state") or {}
    if cs.get("state") not in ("cold", "partial") or any(x.get("status") in JUDGED for x in report.get("breaks", [])):
        return None
    head = "cold cache" if cs["state"] == "cold" else "partial cache (%d%% mapped earlier)" % cs["percent"]
    return ("dyetb check: %s, nothing judged. This is not \"no weak tests\": a warm-up (dyetb warm) fills the cache "
            "so checks spend their budget on breaks." % head)

DECLARATIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)



def load_config(root):
    """The project's dyetb configuration (dyetb/config.py): [tool.dyetb] or .dyetb.toml, validated."""
    from .config import load
    return load(root)


def per_break_timeout(tests, cmap):
    """dyetb's own rule: max(5 s, 10 x clean time of the tests being run). Clean time =
    their measured durations plus the suite's start-up time from the map run."""
    clean = sum(cmap.clean.get(t, {}).get("duration", 0.0) for t in tests) + cmap.startup
    return max(5.0, 10.0 * clean)


def package_root(root, rel):
    """Directory to put on sys.path so `rel` imports from the copy: walk up while __init__.py exists."""
    d = os.path.dirname(rel)
    while d and os.path.exists(os.path.join(root, d, "__init__.py")):
        d = os.path.dirname(d)
    return d


SCREEN_RUNS = 3
DEFAULT_TEST_TIMEOUT = 120.0    # seconds per test in map and screening runs (--test-timeout; 0: none)
PARALLEL_SCREEN_MIN_S = 20.0     # a screening run this long or longer runs beside the others in a copy of the repo


def screen_tests(ws, judges, set_aside, measured, lines, deadline, cache, progress, startup=0.0, durations=None, xc=None,
                 fixed=None, stable_exclusions=None):
    """Flaky tests must not judge: `judges` are run SCREEN_RUNS more times on the real
    code, recording coverage. A judge that does not pass in every run is set aside. A judge counts
    as running a line only if it ran it in every run, including the map run (`lines` is narrowed
    in place). Returns (complete, aside_cov, first_run_tests). Runs are cached by the exact tests.
    fixed: {rel: {line: tests}} credited from the import graph: a module's import runs
    the line for every importing test file, but coverage sees only the first import in a process, so
    these are not narrowed."""
    judges = sorted(judges)
    aside_cov = {}
    first = {}
    xc = xc if xc is not None else getattr(cache, "xc", None)
    if xc and getattr(xc, "on", False):
        # a test that passed every screening run on an earlier commit, with its own
        # file, conftest files and configuration unchanged, is not screened again here (the
        # survivor guard in run_check screens it again if a "no test noticed" rests on it)
        cached = set()
        try:
            for i, t in enumerate(judges):
                if i % 500 == 0:
                    budget.check(deadline, "screening: looking up earlier screening results")
                if xc.screened_ok(t):
                    cached.add(t)
        except budget.BudgetEnded as e:
            if isinstance(e, resources.ResourceEnded):
                raise
            # incomplete, as when a screening run is cut: every caller handles that (also after breaking started)
            if cache is not None:
                cache.budget_ended_in = e.phase
            return False, aside_cov, first
        getattr(cache, "from_xc", set()).update(cached)
        judges = [t for t in judges if t not in cached]
    else:
        cached = set()
    info = {"tests": len(judges) + len(cached), "from_earlier_commits": len(cached), "to_screen": len(judges),
            "runs": SCREEN_RUNS, "runs_done": 0, "runs_from_cache": 0}
    if cache is not None:
        cache.screen_info = info
    if not judges:
        return True, aside_cov, first
    parts = {"tests": judges, "measured": sorted(measured)}
    runs = cache.get("screen", parts) if cache else None
    if runs is not None:
        info["runs_done"] = info["runs_from_cache"] = SCREEN_RUNS
        if progress.detail:
            progress.note("screening: all %d runs for these %d tests are in the cache" % (SCREEN_RUNS, len(judges)))
    if runs is None:
        # each finished run is kept (same tests, same code), so a warm-up the budget cut short
        # continues from the next run; every run is a separate pytest process either way
        runs = (cache.peek("screen-run", parts) if cache else None) or []
        runs = runs[:SCREEN_RUNS]
        info["runs_done"] = info["runs_from_cache"] = len(runs)
        if runs and progress.detail:
            progress.note("screening: resuming from a partial cache: %d of %d runs for these %d tests were already done"
                          % (len(runs), SCREEN_RUNS, len(judges)))
        clean_t = sum((durations or {}).get(t, 0.0) for t in judges) + startup
        jset_ = set(judges)
        cut = {}

        def one_run(w, i):
            """Screening run i in copy w: every judge, in one pytest process, as with one worker."""
            left = deadline - time.perf_counter()
            if left <= 1:
                return None
            progress.note("screening run %d of %d (%d tests)" % (i + 1, SCREEN_RUNS, len(judges)))
            data = os.path.join(w.tmp, "screen%d.data" % i)
            meter = Meter(progress, "screening run %d of %d" % (i + 1, SCREEN_RUNS), len(judges), "tests")
            run = w.run_pytest(nodeids=judges, timeout=min(left, max(60.0, 10 * clean_t)), cov_data=data,
                               cov_include=[w.path(r) for r in measured], per_test=True,
                               tick=(lambda ids, m=meter: m.update(len(set(ids) & jset_))) if progress.detail else None)
            if run.timed_out and left <= max(60.0, 10 * clean_t):
                cut[i] = meter.done
                return ("timed out",)
            meter.update(len(judges), force=meter.done < len(judges))
            got, _, _ = read_lines(w, data, list(measured), shared=run.shared)
            return {"outcomes": {t: ("timeout" if run.timed_out else run.tests.get(t, {}).get("outcome", "not run"))
                                 for t in judges},
                    "durations": {t: run.tests.get(t, {}).get("duration", 0.0) for t in judges},
                    "modules": mods_out(w, run.modules) if i == 0 else {},
                    "lines": {r: {str(k): sorted(v) for k, v in per.items()} for r, per in got.items()}}

        todo = list(range(len(runs), SCREEN_RUNS))
        # the runs left at once, each in its own copy of the repo (as the map's batches), when there is
        # more than one worker and a run is long enough to be worth a copy (or the copies exist already)
        together = (len(todo) > 1 and min(ws.jobs or default_jobs(), len(todo)) > 1
                    and (clean_t >= PARALLEL_SCREEN_MIN_S or ws.__dict__.get("_workers")))
        if together:
            info["parallel"] = min(ws.jobs or default_jobs(), len(todo))
            done = run_batches(ws, todo, one_run, progress)
        else:
            done = {}
            for i in todo:
                done[i] = one_run(ws, i)
                if not isinstance(done[i], dict):
                    break
                runs.append(done[i])
                info["runs_done"] = len(runs)
                if cache and len(runs) < SCREEN_RUNS:
                    cache.put("screen-run", parts, runs)
            done = {}
        for i in todo:
            if isinstance(done.get(i), dict):
                runs.append(done[i])
        if together:
            info["runs_done"] = len(runs)
        if len(runs) < SCREEN_RUNS:
            if cut:
                info["tests_done_in_cut_run"] = max(cut.values())
            if cache and together and len(runs) > info["runs_from_cache"]:
                cache.put("screen-run", parts, runs)       # finished runs are kept, as one at a time
            return False, aside_cov, first
        if cache:
            cache.put("screen", parts, runs)
    jset = set(judges)
    if xc and getattr(xc, "on", False) and len(runs) == SCREEN_RUNS:
        for t in judges:
            if all(r["outcomes"].get(t) == "passed" for r in runs):
                xc.put_screened_ok(t)
    for i, r in enumerate(runs):
        for t in judges:
            o = r["outcomes"].get(t, "not run")
            if stable_exclusions is not None and stable_exclusions.get(t) != o:
                stable_exclusions.pop(t, None)
            if o != "passed" and t not in set_aside:
                set_aside[t] = "run %d of %d on unchanged code: %s" % (i + 1, SCREEN_RUNS, o)
    first = {t: {"outcome": runs[0]["outcomes"].get(t), "duration": runs[0]["durations"].get(t, 0.0)} for t in judges}
    first["__modules__"] = mods_in(ws, runs[0].get("modules", {}))
    for r in runs:
        again = {rel: {int(k): set(v) for k, v in per.items()} for rel, per in r["lines"].items()}
        for rel, per in again.items():
            for ln, ts in per.items():
                for t in ts:
                    if t in set_aside:
                        aside_cov.setdefault(rel, {}).setdefault(ln, set()).add(t)
        empty = frozenset()
        for rel, per in lines.items():
            ag, fx = again.get(rel, {}), (fixed or {}).get(rel, {})
            for ln in list(per):
                # a judge that did not run the line in this run is dropped, unless the import graph credits it
                drop = (per[ln] & jset) - ag.get(ln, empty) - fx.get(ln, empty)
                if drop:
                    keep = per[ln] - drop
                    if keep:
                        per[ln] = keep
                    else:
                        del per[ln]
    return True, aside_cov, first


def _stmt_lines(models, changes, deadline=None):
    """{rel: {first line of statement}} for the changed lines with code (no declarations)."""
    out = {}
    for rel, lines in changes.items():
        budget.check(deadline, "finding the statements of the changed lines")
        m = models[rel]
        for ln in lines:
            node = m.stmt_at(ln)
            if node is not None and not isinstance(node, DECLARATIONS):
                out.setdefault(rel, set()).add(node.lineno)
    return out


def run_check(root, *args, **kw):
    """dyetb check and dyetb warm (_run_check), with disk, memory and a stop signal watched
    (resources.py): when one of them ends the run, the result is "not finished" (exit 3) with what ran
    out, where, what was done and what was used. Never an error with no report."""
    ctx = {"out": kw.get("out") or sys.stdout, "json_path": kw.get("json_path"), "warm": bool(kw.get("warm")),
           "t_start": time.perf_counter()}
    guard = resources.start()
    guard.catch_term()
    try:
        import tempfile
        guard.watch(tempfile.gettempdir())      # the copy of the repo and the logs
        guard.watch(kw.get("cache_dir") or os.path.join(os.path.abspath(root), ".dyetb", "cache"))
        return _run_check(root, *args, _ctx=ctx, **kw)
    except (budget.BudgetEnded, MemoryError, OSError) as e:
        d = resources.diagnose(e)
        if d is None:
            raise
        return _not_finished(ctx, guard, d[0], getattr(e, "phase", None), d[1])
    finally:
        resources.stop()


def _partial_json(ctx, report, phase):
    """The JSON report as it stands, written when each phase starts: a run that is killed outright
    (no signal to catch) still leaves a result that says it did not finish, and where it was."""
    if not ctx.get("json_path"):
        return
    part = dict(report, exit=None, not_finished={
        "reason": "unknown", "phase": phase,
        "what": "dyetb was stopped before it could write its result (killed from outside, or by the system for memory)"})
    part["timing"] = dict(report.get("timing") or {}, total_s=round(time.perf_counter() - ctx["t_start"], 2))
    try:
        _write_json(ctx["json_path"], part)
    except (OSError, ValueError, TypeError):
        pass


def _not_finished(ctx, guard, kind, phase, detail):
    """Disk or memory ran out, or dyetb was told to stop: exit 3 with the report. The copy of the repo
    is already removed (space for the report); the logs are kept."""
    out, warm = ctx["out"], ctx["warm"]
    report = ctx.get("report")
    if report is None:
        report = {"schema_version": 1, "tool": "dyetb check", "version": __version__, "footer": FOOTER}
    pg, ws = ctx.get("pg"), ctx.get("ws")
    if phase is None:
        phase = pg.phases[-1]["phase"] if pg is not None and pg.phases else "starting"
    tm = report.setdefault("timing", {})
    tm["total_s"] = round(time.perf_counter() - ctx["t_start"], 2)
    report["exit"] = BUDGET
    report["not_finished"] = {"reason": kind, "what": resources.WORDS[kind], "phase": phase, "detail": detail}
    res = report["resources"] = guard.metrics()
    lines = ["dyetb %s: not finished: %s during %s." % ("warm" if warm else "check", resources.WORDS[kind], phase),
             "  " + detail[:1].upper() + detail[1:] + "."]
    lines.append("  %s" % ("No break was tried; this is not a check." if warm else
                           "No verdict follows from this run: it is not a check and not a pass (exit %d)." % BUDGET))
    done = []
    if warm and ctx.get("warm_end") is not None:
        try:        # the warm-up status (dyetb cache-status) and what the cache now holds
            done += [ln for ln in ctx["warm_end"](False).split("\n")[1:]
                     if ln.strip() and "this is not a check" not in ln]
        except Exception:  # noqa: BLE001  (the status is an extra; the result below is not)
            pass
    else:
        m = report.get("map") or {}
        if m:
            done.append("  Coverage map: %s of %s test files mapped." % (m.get("files_mapped", "?"), m.get("test_files", "?")))
        br = ctx.get("breaks")
        if br is not None:
            judged = sum(1 for x in br if x.get("status") in JUDGED)
            report["breaks_judged_before_stop"] = judged
            report["breaks_tried_before_stop"] = len(br)
            done.append("  Breaks: %d tried, %d judged before it stopped; their verdicts are not reported, "
                        "because the run did not finish." % (len(br), judged))
        if not done:
            done.append("  Nothing was judged before it stopped.")
    lines += done
    fmt = lambda v: "not measured" if v is None else "{:,.0f} MB".format(v)      # noqa: E731
    lines.append("  Memory: dyetb's peak %s, the largest test process %s%s." % (
        fmt(res["dyetb_peak_memory_mb"]), fmt(res["largest_test_process_memory_mb"]),
        "; limit %s (%s)" % (fmt(res["memory_limit_mb"]), res["memory_limit_from"]) if res["memory_limit_mb"] else ""))
    for d in res["disk"]:
        lines.append("  Disk that holds %s: %s free at the start, %s at the lowest." % (
            d["path"], fmt(d["free_mb_at_start"]), fmt(d["free_mb_lowest"])))
    ts = ", ".join("%s %.0f s" % (k[:-2].replace("_", " "), v) for k, v in tm.items()
                   if k.endswith("_s") and isinstance(v, (int, float)))
    lines.append("  Time so far: %s." % ts)
    if ws is not None:
        report["logs"] = ws.tmp
        lines.append("  Logs of this run are kept in %s." % ws.tmp)
    lines.append("\n" + FOOTER)
    text = "\n".join(lines)
    try:
        print(text, file=out, flush=True)
    except OSError:     # the report itself goes to the full disk: say it where it can still be said
        try:
            print(text, file=sys.stderr, flush=True)
        except OSError:
            pass
    try:
        _write_json(ctx.get("json_path"), report)
    except (OSError, ValueError, TypeError) as e:
        print("dyetb: the JSON report could not be written to %s (%s)." % (ctx.get("json_path"), e), file=sys.stderr)
    return BUDGET


def _run_check(root, base=None, all_lines=False, budget_s=120.0, json_path=None, out=None, cap_factor=7,
               use_fork=True, stop_first=True, full=False, cache_dir=None, use_cache=True, coverage_data=None,
               progress_stream=None, quiet=False, lazy_screen=False, ordered_widen=False, cross_commit=True, warm=False,
               tasks_dir=None, suite=None, jobs=0, shard=None, shard_seed=0, defer=None, defer_slowest=0,
               times_report=None, stop_before_s=None, map_share=None, stop_after=None, test_timeout=None, index=None, use_index=True, tests=None, _ctx=None):
    """lazy_screen, ordered_widen: experimental, off by default.
    warm (`dyetb warm`): treat every line as changed, map every test file that reaches the code
    and screen every test that runs it, store both in the cross-commit cache, and stop before any break.
    stop_after="map" (`dyetb warm --stop-after map`): stop once the map is stored, before screening.
    tests (--tests): judge with these test files only, no map and no screening (scoped.py).
    index: an index of recorded test runs (`dyetb merge`); default .dyetb/index.sqlite when it is there (indexed.py)."""
    if warm:
        all_lines, full, cross_commit, use_cache = True, False, True, True
    shard = shard if warm else None      # (k, n): this warm-up maps the k-th of n balanced parts (warmshard.py)
    out = out or sys.stdout
    t_start = time.perf_counter()
    # time kept back for finishing after the last run is stopped (writing the report, removing the
    # copy), so the whole check ends inside the budget: 2% of it, at least 1 s and at most 30 s
    reserve = min(30.0, max(1.0, 0.02 * budget_s))
    # --stop-before: stop the work this long before the budget ends, so that what comes after dyetb
    # (the job's cache save) always has time; dyetb warm keeps 10% of its budget by default
    if stop_before_s is None and warm:
        stop_before_s = 0.1 * budget_s
    stop_before_s = min(max(0.0, stop_before_s or 0.0), 0.9 * budget_s)
    deadline = t_start + budget_s - max(reserve, stop_before_s)
    # --map-share: a check maps for at most this share of its budget, then judges with the map it has;
    # lines a test file left unmapped may reach are "not judged: map incomplete" (_not_judged_map)
    map_share = min(1.0, max(0.05, map_share if map_share is not None else MAP_SHARE))
    # the share is time spent mapping (the narrow map and the wider ones together), not a point in time
    mclock = _MapClock(float("inf") if warm else map_share * budget_s, deadline)
    pg = Progress(t_start, progress_stream, quiet, detail=warm)
    root = os.path.abspath(root)
    cfg = load_config(root)
    filt = Filter(user_calls=cfg.get("arid_calls", ()), disabled=cfg.get("disable_rules", ()))
    report = {"schema_version": 1, "tool": "dyetb check", "version": __version__, "root": root, "footer": FOOTER,
              "budget_s": budget_s, "stop_before_s": round(stop_before_s, 1), "map_share": None if warm else map_share, "mode": "warm: map and screen only, no breaks" if warm else "full" if full else "narrow, then wider for every negative verdict"}

    report["all_tests"] = not stop_first
    if tests:
        from . import scoped
        named, why = scoped.name_files(root, tests)
        if why:
            print("dyetb could not run: %s" % why, file=out)
            return 2
        report.update({"mode": "scoped: only the named test files", "test_files": named})
    ctx = _ctx if _ctx is not None else {"t_start": t_start, "json_path": json_path}
    ctx.update(report=report, pg=pg)
    pg.on_phase = lambda name: _partial_json(ctx, report, name)
    pg.phase("finding changed lines")
    # configured source paths win over detection: every .py file that is not a test by its name is a
    # candidate, then those outside the source paths are listed, not checked
    is_src = None if cfg.source is None else (lambda rel: not gitdiff.is_test_name(rel))
    if all_lines:
        changes, base_ref, how = gitdiff.all_lines(root, is_src), None, "--all: every line counts as changed"
    else:
        if not gitdiff.is_repo(root):
            print("dyetb could not run: %s is not a git repository (use --all to treat every line as changed)" % root, file=out)
            return 2
        if base:
            base_ref, how = base, "given with --base"
        else:
            base_ref, how = gitdiff.default_base(root)
        changes = gitdiff.changed_lines(root, base_ref, is_src)
    report.update({"base": base_ref, "base_how": how})
    report["configuration"] = cfg.where
    if cfg.source is not None:
        report["outside_source"] = sorted(rel for rel in changes if not cfg.is_source(rel))
        changes = {rel: ls for rel, ls in changes.items() if cfg.is_source(rel)}

    models, parse_errors = {}, []
    for rel in list(changes):
        if time.perf_counter() >= deadline:
            return _ended_early(report, "reading the changed files", t_start, json_path, out, warm)
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                models[rel] = FileModel(rel, fh.read(), filt)
        except (SyntaxError, UnicodeDecodeError, ValueError) as e:
            parse_errors.append({"file": rel, "error": str(e)})
            changes.pop(rel)
    report["parse_errors"] = parse_errors
    # blank lines and comment-only lines are not code; they are counted as changed, never judged
    changed_count = {rel: len(lines) for rel, lines in changes.items()}
    changes = {rel: [ln for ln in lines if ln in models[rel].code_lines] for rel, lines in changes.items()}
    no_code = {rel: changed_count[rel] for rel, lines in changes.items() if not lines}
    changes = {rel: lines for rel, lines in changes.items() if lines}

    ev = None       # what the index says; the steps it adds are in indexed.py
    if use_index and not warm and suite is None:
        from .ti import breaks as tib
        ix = index or os.path.join(root, tib.DEFAULT)
        ev = tib.Evidence(ix if index or os.path.exists(ix) else None, root, "no index at %s" % (index or tib.DEFAULT))
        report["index"] = {"path": ix, "mode": ev.mode, "why": ev.why}

    if not changes and not no_code:
        report.update({"files": {}, "breaks": [], "findings": [], "exit": NOTHING_JUDGED,
                       "nothing_judged": "no changed Python lines outside tests"})
        report["cache_state"] = {"state": "not needed", "why": "no changed Python lines, so no test was run"}
        print("dyetb check: no changed Python lines outside tests (base: %s, %s)." % (base_ref, how), file=out)
        print("  " + _cache_line(report["cache_state"], (report.get("cache") or {}).get("reuse")), file=out)
        if report.get("outside_source"):
            print("  %d changed .py file%s outside the source paths in %s, not checked: %s."
                  % (len(report["outside_source"]), "" if len(report["outside_source"]) == 1 else "s", cfg.where,
                     ", ".join(report["outside_source"][:5])), file=out)
        print("  No break was tried, so nothing was measured. This is not a pass (exit %d)." % NOTHING_JUDGED, file=out)
        print("\n" + FOOTER, file=out)
        _write_json(json_path, report)
        return NOTHING_JUDGED

    # when no changed line can be broken, say so before building anything
    try:
        plan = _static_plan(models, changes, deadline)
    except budget.BudgetEnded as e:
        if isinstance(e, resources.ResourceEnded):
            raise
        return _ended_early(report, e.phase, t_start, json_path, out, warm)
    if plan is not None:
        files = {rel: {"changed": n, "executable": 0, "reached": [], "unreached": [], "import_only": [],
                       "only_failing_tests": []} for rel, n in no_code.items()}
        for rel, fr in plan.items():
            files[rel] = {**fr, "changed": changed_count[rel]}
        filtered = {}
        for fr in files.values():
            for why in fr.get("filtered", {}).values():
                filtered[why] = filtered.get(why, 0) + 1
        report.update({"files": files, "filtered_lines_by_rule": filtered, "breaks": [], "findings": [],
                       "short_circuit": True, "exit": NOTHING_JUDGED,
                       "cache_state": {"state": "not needed", "why": "no changed line can be broken, so no test was run"},
                       "nothing_judged": "no changed line can be broken",
                       "timing": {"total_s": round(time.perf_counter() - t_start, 2)}})
        _categorize(files, models, changes)
        _print_short(report, out)
        _write_json(json_path, report)
        return NOTHING_JUDGED

    tm = {}
    report["timing"] = tm
    report["phases"] = pg.phases
    pg.phase("copying the repo")
    t_mark = time.perf_counter()
    ws = Workspace(root, jobs=jobs or 0)
    ctx["ws"] = ws
    tm["copy_s"] = round(time.perf_counter() - t_mark, 2)
    # per-test timeout in map and screening runs: --test-timeout, else test_timeout in the configuration
    tt = test_timeout if test_timeout is not None else ws.config.get("test_timeout", DEFAULT_TEST_TIMEOUT)
    try:
        ws.test_timeout = max(0.0, float(tt))
    except (TypeError, ValueError):
        ws.close()
        print("dyetb could not run: test_timeout must be a number of seconds (0: no per-test timeout), not %r" % (tt,),
              file=sys.stderr)
        return 2
    report["test_timeout_s"] = ws.test_timeout
    report["jobs"] = ws.jobs or default_jobs()

    wst = {"map": {"test_files": None, "mapped": 0}, "screening": {"tests": None, "runs": SCREEN_RUNS, "runs_done": 0},
           "test_files": None, "judges": None, "set_aside": []}

    def warm_end(complete, map_wall=0.0, files_here=0, screen_run_s=None, ran_out=True):
        """dyetb warm: keep the status for cache-status; when the budget ended, say what was
        finished, what remains, and an estimate of the time still needed."""
        from . import warmstatus
        wst["complete"] = complete
        lines = []
        if not complete and ran_out:
            wst["estimate_s"], wst["estimate_basis"] = warmstatus.estimate(wst, map_wall, files_here, screen_run_s)
            lines = ["dyetb warm: the %.0f s budget ended before the warm-up finished%s." % (
                budget_s, " (work stopped %.0f s before its end, --stop-before, so the cache can be saved)" % stop_before_s
                if stop_before_s >= 1 else "")] + warmstatus.describe_cut(wst)
            lines.append("  Finished parts are kept in the cache at %s: running dyetb warm again continues from there."
                         % (cache.dir if cache is not None else "(none)"))
            lines.append("  No break was tried; this is not a check.")
        if cache is not None and cache.dir and wctx.get("counts") is not None:
            # the time of every test file, and the deferred files no warm-up has mapped yet (warmest.py)
            from . import warmest
            base = os.path.dirname(cache.dir)
            est = getattr(pg, "estimator", None)
            here = dict(est.files) if est is not None else {}
            rows = warmest.times_rows(wctx["counts"], here, {f: v for f, v in wctx["known"].items() if f not in here},
                                      set(wctx.get("deferred", [])), set())
            commit = gitdiff._git(root, "rev-parse", "--short", "HEAD", check=False) if gitdiff.is_repo(root) else None
            paths = warmest.write_times(base, times_report, rows, os.path.basename(cache.dir), commit)
            report["mapping_times"] = {"files": rows, "written": paths}
            wst["deferred"] = warmest.write_deferred(base, wctx.get("deferred", []), cache.xc)
            measured = [r for r in rows if r["source"] == "mapped in this run" and r["seconds"] is not None][:5]
            if measured:
                lines.append("  Slowest test files mapped in this run: %s." % ", ".join(
                    "%s (%s)" % (r["file"], warmest.human(r["seconds"])) for r in measured))
            if wst["deferred"]:
                lines.append("  Deferred to a later warm-up, not mapped yet: %d test files (%s%s). Until a warm-up maps "
                             "them, checks do not run them and do not judge lines only they may reach."
                             % (len(wst["deferred"]), ", ".join(wst["deferred"][:5]),
                                " and %d more" % (len(wst["deferred"]) - 5) if len(wst["deferred"]) > 5 else ""))
            if paths:
                lines.append("  Time of every test file: %s." % paths[min(1, len(paths) - 1)])
        ru = (report.get("cache") or {}).get("reuse") or {}
        if ru.get("verdict") == "discarded":
            lines.append("  The stored cache was discarded at start-up: %s." % "; and ".join(ru.get("why") or []))
        report["warm"] = {k: wst.get(k) for k in ("complete", "map", "screening", "estimate_s", "estimate_basis", "deferred",
                                                   "stopped_after")}
        if cache is not None and cache.dir:
            warmstatus.write_status(os.path.dirname(cache.dir), os.path.basename(cache.dir)
                                    + ("" if shard is None else ".shard-%d-of-%d" % shard), root, wst)
        return "\n".join(lines)

    cache = early = None
    line_aside = {}      # line_aside: (file, statement line) -> tests set aside while judging a break there
    wctx = {}       # dyetb warm: test counts, measured times and deferred files, for the times report
    ctx["warm_end"] = warm_end

    def _mapped_so_far():
        """A warm-up stopped inside the map: count the entries the cache already holds."""
        try:
            if warm and cache is not None and cache.xc.on and wst["map"]["test_files"]:
                from .warmstatus import stored_maps
                wst["map"]["mapped"] = max(wst["map"]["mapped"], len(stored_maps(cache.xc, ctx.get("wide") or [])))
        except Exception:  # noqa: BLE001
            pass

    def note_invalid():
        if cache is not None and getattr(cache, "xc", None) is not None and cache.xc.on:
            report["cache_invalidated"] = cache.xc.invalidation()

    def give_verdicts(done, open_lines=()):
        """The class of every result, and the evidence file for the next index when recordings are kept here."""
        report["verdicts"] = indexed.verdicts(done, report.get("files") or {}, open_lines)
        report["classes"] = {c: sum(1 for v in report["verdicts"] if v["class"] == c) for c in CLASSES}
        report["pytest_runs"], report["test_runs"] = len(ws.counts), sum(ws.counts)
        recs = os.path.join(root, ".dyetb", "records")
        if ev is None or not (index or ev.path or os.path.isdir(recs)):
            return
        rows = indexed.evidence_rows(done, report["verdicts"], ev)
        if rows:
            from .ti import breaks as tib
            try:
                report["index"]["evidence"] = tib.write(recs, "check", root, rows, report.get("set_aside"), stop_first, ev.mode)
            except OSError as e:
                report["index"]["evidence_error"] = str(e)

    def finish(code, msg=None):
        tm["total_s"] = round(time.perf_counter() - t_start, 2)
        report["exit"] = code
        if code == BUDGET and not warm:     # ended before the map or the screening was done: what the index settled stands
            if early is not None:
                report["breaks"] = [x for x in ctx.get("breaks") or () if x["status"] == "caught"]
            give_verdicts(report.get("breaks") or [], [(rel, ln) for rel, ls in changes.items() for ln in ls
                                                       if models[rel].break_for_line(ln, None)[0] is not None])
        note = keep_note(ws, code, report)
        note_invalid()
        if msg and not warm:
            report.setdefault("cache_state", {"state": None})
            first = _cache_first_line(report)
            msg = ((first + "\n") if first else "") + msg + "\n  " + _cache_line(report["cache_state"], (report.get("cache") or {}).get("reuse"))
        if msg and _invalid_line(report):
            msg += "\n  " + _invalid_line(report)
        if msg:
            print(msg, file=out)
            if note:
                print("  " + note, file=out)
            print("\n" + FOOTER, file=out)
        _write_json(json_path, report)
        return code

    set_aside = {}

    def judge_break(b, tests, prior, cm):
        r = engine.run_break(ws, b.file, models[b.file].apply(b), tests, set_aside, lambda ts: per_break_timeout(ts, cm),
                             stop_first=stop_first, deadline=deadline, prior=prior, line_aside=line_aside,
                             line_key=(b.file, models[b.file].stmt_start(b.line)))
        return {**b.to_dict(), "description": b.describe(), **r}

    def by_worth(cm):
        """The order of breaks when an index is there (ti/breaks.order): the last of a break's three fields is its tests, or its function."""
        from .ti import breaks as tib
        useful = ev.usefulness()
        dur = lambda ts: cm.startup + sum(sorted(cm.clean.get(t, {}).get("duration", 0.0) for t in ts)[:10])
        cost = lambda x: dur(x[2]) if isinstance(x[2], list) else dur(cm.tests_for(x[0].file, x[1].lineno))
        return lambda items: tib.order(items, useful, cost)

    try:
        for rel in changes:
            ws.add_import_root(package_root(ws.root, rel))
        groups = ws.config_groups()
        if groups and ws.roots is None:      # each subproject's tests run with its own pytest configuration
            report["pytest_configurations"] = groups
        if ws.roots is not None:
            report["test_roots"] = [{"path": r.path, "command": list(r.command), "cwd": r.cwd} for r in ws.roots]
        report["setup"] = ("from %s: " % cfg.where if cfg.where else "detected (no dyetb configuration): ") + ws.detected()
        pg.note(report["setup"])
        if tests:
            alien = [f for f in named if ws.roots is not None and ws.config.root_of(f) is None]
            code, why = (2, "%s is under none of the test roots in %s" % (alien[0], cfg.where)) if alien else scoped.run(
                ws, root, named, changes, models, ev, report, pg, deadline, t_start, use_fork, stop_first)
            for rel, n in changed_count.items():
                report.setdefault("files", {}).setdefault(rel, {"executable": 0})["changed"] = n
            tm["total_s"] = round(time.perf_counter() - t_start, 2)
            report.update({"exit": code, "cache_state": {"state": "off", "why": "--tests uses no cache"}})
            if why:
                report["nothing_judged"] = why
            _attach_tasks(report, root, tasks_dir)
            note = keep_note(ws, code, report)
            scoped.show(report, why, code, out)
            if note:
                print(note, file=out)
            _write_json(json_path, report)
            return code
        pg.phase("choosing tests")
        t_mark = time.perf_counter()
        cache = Cache(cache_dir or os.path.join(root, ".dyetb", "cache"), state_key(ws.root), enabled=use_cache)
        report["cache"] = {"dir": cache.dir, "enabled": bool(cache.dir)}
        if cache.dir:
            # reused or discarded, and why, said at start-up (xcache.reuse)
            from .xcache import reuse
            verdict, why_msg, report["cache"]["reuse"] = reuse(os.path.dirname(cache.dir))
            pg.note(why_msg)
        # the cross-commit cache rides on the per-commit one (off with --no-cache)
        cache.xc = XCache(cache_dir or os.path.join(root, ".dyetb", "cache"), ws.root, enabled=use_cache and not full and cross_commit)
        cache.from_xc = set()
        if cache.xc.on:
            report["cache_key"] = {"pyproject": cache.xc.key_mode, "why": cache.xc.key_mode_why}
            if cache.xc.key_mode != "narrow":
                pg.note("cache key: pyproject.toml counts whole, [project] metadata and dependency lists included (%s)"
                        % cache.xc.key_mode_why)
        import_dirs = sorted({("" if os.path.relpath(p, ws.root) == "." else os.path.relpath(p, ws.root).replace(os.sep, "/"))
                              for p in ws.import_roots})
        tm["state_key_s"] = round(time.perf_counter() - t_mark, 2)
        t_g = time.perf_counter()
        from .imports import SpecStore
        budget.check(deadline, "copying the repo")
        graph = ImportGraph(ws.root, import_dirs,
                            store=SpecStore(os.path.join(os.path.dirname(cache.dir), "imports.json")) if cache.dir else None,
                            deadline=deadline)
        cache.xc.graph = graph
        cache.xc.src_root = root
        tm["import_graph_s"] = round(time.perf_counter() - t_g, 2)
        report["import_graph"] = {"files": len(graph.files), "parsed": graph.parsed, "from_cache": graph.reused}
        if full:
            narrow = wide = None
            dist = {}
        else:
            narrow, wide, dist = graph.select(list(changes))
            # only test files the repo's own pytest configuration collects (testpaths, python_files,
            # norecursedirs, collect_ignore): one collect-only run, cached
            if warm:
                pg.phase("collecting", "the repo's own pytest configuration")
            else:
                pg.note("collecting tests (the repo's own pytest configuration)")
            t_c = time.perf_counter()
            got = cache.get("collect", {"what": "default"})
            from_cache = got is not None
            report["collection"] = {"mode": "this commit's cache"} if from_cache else None
            if got is None and cache.xc.on:
                # per test file: only the new and changed test files are collected (collectcache.py)
                from . import collectcache
                got, report["collection"], col_run = collectcache.incremental(
                    ws, cache.xc, graph, max(1.0, deadline - time.perf_counter()))
                if got is not None:
                    cache.put("collect", {"what": "default"}, got)
                    pg.note("collection: %d of %d test files from the cache, %d collected now (new or changed)"
                            % (report["collection"]["from_cache"], report["collection"]["test_files"],
                               report["collection"]["collected_now"]))
                elif col_run is not None and col_run.timed_out:
                    if warm:
                        return finish(3, warm_end(False))
                    return finish(3, _setup_unfinished(report, "collecting the tests", "pytest --collect-only"))
            if got is None:
                col = ws.run_pytest(extra=("--collect-only",), fresh=True, timeout=max(1.0, deadline - time.perf_counter()))
                if col.timed_out:
                    if warm:
                        return finish(3, warm_end(False))
                    return finish(3, _setup_unfinished(report, "collecting the tests", "pytest --collect-only"))
                if col.crashed or col.internal_error or col.returncode == 4:
                    report["collection_failure"] = {"returncode": col.returncode, "internal_error": col.internal_error}
                    if col.returncode == 4 and not col.internal_error:
                        return finish(2, "dyetb could not run: pytest rejected collection arguments.\n" + col.stderr_tail[-2000:])
                if col.crashed or col.internal_error:       # a crashed collection is not cached and not used
                    why = ", exit 3: internal error" if col.internal_error else ""
                    return finish(2, "dyetb could not run: pytest crashed while collecting the tests (pytest --collect-only%s).\n"
                                  % why + col.stderr_tail[-2000:])
                got = {"collected": col.collected, "failed": col.collect_failed, "wall": round(col.wall, 2)}
                if col.collected:
                    cache.put("collect", {"what": "default"}, got)
                    if cache.xc.on:
                        from . import collectcache
                        collectcache.store(cache.xc, graph, got)
                report["collection"] = dict(report.get("collection") or {}, mode="full")
            tm["collect_s"] = round(time.perf_counter() - t_c, 2)
            collectable = {n.split("::", 1)[0] for n in got["collected"]}
            report["selection_collected_tests"] = len(got["collected"])
            if warm:
                pg.end("collecting", "%d tests%s" % (len(got["collected"]), " (from the cache)" if from_cache else ""))
            if collectable:
                dropped = sorted(set(wide) - collectable)
                narrow = [f for f in narrow if f in collectable]
                wide = [f for f in wide if f in collectable]
                # never silently: each test file left out, and why
                blind = set(getattr(graph, "blind", []))
                uncollected = [dict(file=f, **_why_uncollected(f, got.get("failed") or {}, ws.config, ws.root)) for f in dropped if f not in blind]
                report["selection_not_collected"] = uncollected
                report["selection_not_collected_by_repo_config"] = [x["file"] for x in uncollected if x["kind"] == "config"]
                if uncollected:
                    nerr = sum(1 for x in uncollected if x["kind"] == "error")
                    pg.note("%s that import%s the changed code not collected (%d failed to collect: lines they may reach are not judged)"
                            % (n_(len(uncollected), "test file"), "s" if len(uncollected) == 1 else "", nerr))
            # test files named after a changed module first (test_totals.py for totals.py), then by import distance
            named = _name_matcher(changes)
            narrow = sorted(narrow, key=lambda f: (not named(f), dist.get(f, 99), f))
            wide = sorted(wide, key=lambda f: (not named(f), dist.get(f, 99), f))
            if warm and wide:
                # deferring the slowest or named test files to a later warm-up (warmest.py), before any shard split
                from . import warmest
                wctx["counts"] = warmest.file_counts(got["collected"], wide)
                wctx["known"] = warmest.known_times(cache.xc, wide)
                if defer or defer_slowest:
                    later, why = warmest.choose_deferred(wide, wctx["counts"], wctx["known"], defer, defer_slowest,
                                                         set(wctx["known"]))
                    for w_ in why:
                        pg.note(w_)
                    if later:
                        wctx["deferred"] = later
                        report["deferred"] = {"files": later, "patterns": list(defer or []), "slowest": defer_slowest,
                                              "tests": sum(wctx["counts"][f] for f in later)}
                        pg.note("deferred to a later warm-up: %d test files (%d tests), not mapped now: %s%s"
                                % (len(later), report["deferred"]["tests"], ", ".join(later[:5]),
                                   " and %d more" % (len(later) - 5) if len(later) > 5 else ""))
                        wide = [f for f in wide if f not in set(later)]
                        narrow = [f for f in narrow if f not in set(later)]
            if not warm and not full and cache.xc.on:
                # test files a warm-up deferred and none has mapped since: not run here; lines only
                # they may reach are not judged (_not_judged_by)
                from . import warmest
                pending = [f for f in warmest.read_deferred(os.path.dirname(cache.dir) if cache.dir else None)
                           if f in set(wide) and cache.xc.get_map(f) is None]
                if pending:
                    report["deferred"] = {"files": pending, "from": "a warm-up (dyetb warm --defer)"}
                    pg.note("%d test files a warm-up deferred are not mapped yet, so not run: lines only they may "
                            "reach are not judged" % len(pending))
                    wide = [f for f in wide if f not in set(pending)]
                    narrow = [f for f in narrow if f not in set(pending)]
            if shard is not None:
                from .warmshard import split
                parts = split(wide, got["collected"], shard[1], shard_seed)
                mine = set(parts[shard[0] - 1])
                report["shard"] = {"k": shard[0], "n": shard[1], "seed": shard_seed, "test_files": len(mine),
                                   "of": len(wide), "files": sorted(mine),
                                   "tests": sum(1 for x in got["collected"] if x.split("::", 1)[0] in mine)}
                pg.note("shard %d of %d (seed %d): %d of %d test files, %d tests" % (
                    shard[0], shard[1], shard_seed, len(mine), len(wide), report["shard"]["tests"]))
                wide = [f for f in wide if f in mine]
                narrow = [f for f in narrow if f in mine]
                if wctx.get("counts") is not None:     # the times report covers this shard's files
                    wctx["counts"] = {f: c for f, c in wctx["counts"].items() if f in mine}
                if not wide:
                    report["warm"] = {"complete": True, "shard_empty": True}
                    return finish(0, "dyetb warm: shard %d of %d has no test files (%d test files reach the code, "
                                     "split %d ways). Nothing to map; this is not a check." % (shard[0], shard[1], sum(map(len, parts)), shard[1]))
        if warm and wide:
            # an estimate of a cold warm-up, before any test has run (warmest.py), then a measured one
            from . import warmest
            from .mapping import _batches
            counts = warmest.file_counts(got["collected"], wide)
            n_cold = len(_batches(list(wide), 8))
            lanes = min(ws.jobs or default_jobs(), n_cold)
            est_lines, report["warm_estimate"] = warmest.cold(counts, got.get("wall"), lanes, n_cold,
                                                              {f: v for f, v in wctx["known"].items() if f in counts})
            for ln in est_lines:
                pg.note(ln)
            pg.estimator = warmest.Measured(pg, counts, got.get("wall"), n_cold, lanes)
        # ---- the index: judge what a few likely tests can settle, before any map is made ------------
        if ev is not None and ev.ix is not None:
            t_i = time.perf_counter()
            if full or coverage_data:
                ev.mode, ev.why = "none", ["not used with %s" % ("--full" if full else "--coverage-data")]
            else:
                pg.phase("index", "tests recorded as running the changed functions")
                ev.settle(got["collected"], got.get("failed") or {}, list(changes))
                report["index"]["read_s"] = round(time.perf_counter() - t_i, 2)
                if stop_first:      # --all-tests asks for every test on every break
                    early = indexed.Early(ws, ev, models, changes, set_aside, deadline, pg, lambda b, ts, prior=(): judge_break(b, ts, prior, early.map),
                                          lambda ts: per_break_timeout(ts, early.map), use_fork)
                    early.run(early.targets(DECLARATIONS, _inside_function), by_worth(early.map))
                    report["index"]["early"] = early.info
                    if early.first:
                        tm["first_verdict_s"] = round(early.first[0] - t_start, 2)
                        report["first_verdict"] = {"pytest_runs": early.first[1], "test_runs": early.first[2]}
                    ctx["breaks"] = list(early.done.values())
                open_ = early.open_files(DECLARATIONS) if early else list(changes)
                more = set()
                if ev.mode == "current":
                    more, open_ = indexed.required_files(ev, models, changes, open_, DECLARATIONS, _inside_function)
                    report["index"]["files_chosen"] = len(more)
                if len(open_) < len(changes):       # the import graph is only asked about files with something left to judge
                    n2, w2, _ = graph.select(open_) if open_ else ((), (), {})
                    # as without an index: the files that import the code first, the others only for what is left after them
                    wide = [f for f in list(wide) + sorted(more - set(wide)) if f in more or f in set(w2)]
                    narrow = [f for f in narrow if f in more or f in set(n2)] or list(wide)
            report["index"].update(mode=ev.mode, why=ev.why)
            tm["index_s"] = round(time.perf_counter() - t_i, 2)
        budget.check(deadline, "choosing tests")
        ext = read_external(coverage_data, ws, list(changes)) if coverage_data else None
        report["selection"] = {"narrow_test_files": None if narrow is None else len(narrow),
                               "wide_test_files": None if wide is None else len(wide),
                               "existing_coverage": coverage_data if ext is not None else None,
                               "existing_coverage_usable": None if not coverage_data else ext is not None}
        tm["choosing_s"] = round(time.perf_counter() - t_mark, 2)
        if narrow is not None:
            pg.note("%d test files import the changed code directly; %d directly or through other modules"
                    % (len(narrow), len(wide)))

        # ---- the coverage map (narrow set) ---------------------------------------------------
        t_mark = time.perf_counter()
        if ext is not None:
            pg.phase("coverage map", "using the existing coverage data in %s" % coverage_data)
            from .covmap import CovMap
            cmap = CovMap(clean={}, lines={r: {ln: set(ts) for ln, ts in per.items()} for r, per in ext.items()},
                          import_only={}, measured_files={}, wall=0.0, startup=0.0, run=None)
            minfo = {"complete": True, "from_existing_coverage": True}
        else:
            pg.phase("coverage map", "all tests" if narrow is None else "%d test files" % len(wide if warm else narrow))
            # warm-up maps every test file that reaches the code, directly or through other modules
            if warm:
                wst["test_files"] = list(wide)
                wst["map"]["test_files"] = len(wide)
                ctx["wide"] = list(wide)
            cmap, minfo = mclock.run(map_files, ws, wide if warm else narrow, list(changes), mclock.until(), cache, pg)
        tm["coverage_map_s"] = round(time.perf_counter() - t_mark, 2)
        if warm:
            # mapped: the test files with a stored, valid entry (the count cache-status gives)
            if cache.xc.on:
                from .warmstatus import stored_maps
                wst["map"]["mapped"] = len(stored_maps(cache.xc, wide))
            else:
                wst["map"]["mapped"] = minfo.get("files_mapped", 0)
            wst["no_entry"] = dict(minfo.get("no_entry") or {})
            wst["map"]["from_earlier_runs"] = minfo.get("from_cache", 0)
            pg.end("coverage map", "%d of %d test files mapped%s" % (
                minfo.get("files_mapped", 0), len(wide), "" if minfo["complete"] else " (the budget ended)"))
        if not warm:
            report["cache_state"] = _cache_state(minfo, cache) if ext is None else {"state": "not needed",
                                                                                    "why": "existing coverage data used"}
        report["map"] = {**minfo, "tests": len(cmap.clean),
                         "not_passing_clean": sorted(n for n, r in cmap.clean.items() if r["outcome"] != "passed"),
                         "outside_copy": cmap.outside_copy}
        if not stop_first:
            report["test_durations"] = {n: t["duration"] for n, t in cmap.clean.items() if "duration" in t}
        if suite is not None and (minfo.get("crashed_batches") or minfo.get("collection_incomplete")):
            return finish(2, "dyetb suite: incomplete baseline collection")
        if early is not None:
            early.merge_into(cmap)
        if not minfo["complete"] and warm:
            here = max(minfo.get("files_seen_done", 0), minfo.get("files_mapped", 0)) - minfo.get("from_cache", 0)
            return finish(3, warm_end(False, minfo.get("wall_s", 0.0), here))
        if warm and stop_after == "map":
            # --stop-after map: every map entry is in the cache already (written per batch); stopping here lets
            # the job save the cache before screening, so a job killed later loses only the screening
            wst["stopped_after"] = "map"
            end_lines = warm_end(False, ran_out=False)
            fc = minfo.get("from_cache", 0)
            return finish(0, "dyetb warm: mapped %d tests in %d test files in %.0fs%s; stopped after the map "
                             "(--stop-after map), screening not started.\n"
                             "  Stored in the cache at %s. Save the cache now; run dyetb warm again (without --stop-after) "
                             "to screen: it reuses this map. No break was tried; this is not a check."
                          % (len(cmap.clean), wst["map"]["mapped"], time.perf_counter() - t_start,
                             " (%d of %d test files were already mapped)" % (fc, len(wide)) if fc else "", cache.dir)
                          + ("\n" + end_lines if end_lines else ""))
        if not minfo["complete"] and (narrow is None or not cmap.clean or not minfo.get("unmapped")):
            return finish(3, _setup_unfinished(report, "the coverage map", "%d of %d test files mapped"
                                               % (minfo["files_mapped"], minfo["test_files"])))
        if not minfo["complete"]:
            # judge with the partial map: what the unmapped test files may reach is not judged (_not_judged_map)
            why = mclock.stopped_by()
            report["map_incomplete"] = {"files": list(minfo["unmapped"]), "mapped": minfo["files_mapped"],
                                        "of": minfo["test_files"], "map_share": map_share, "stopped_by": why}
            pg.note("coverage map: %d of %d test files mapped when the %s ended; judging with the map so far "
                    "(lines the other %d may reach are not judged)" % (
                        minfo["files_mapped"], minfo["test_files"],
                        "mapping share (%d%% of the budget, --map-share)" % round(100 * map_share) if why == "share"
                        else "budget", len(minfo["unmapped"])))
        stray = sorted(n for n in cmap.clean if not os.path.exists(ws.path(n.split("::", 1)[0])))
        if cmap.clean and len(stray) == len(cmap.clean):     # safety net: no mapped test id names a file in the copy
            return finish(2, _ids_mismatch(stray))
        if ext is None and (narrow is None or narrow) and not cmap.clean:
            return finish(2, "dyetb could not run: the test suite did not run in the working copy.\n" + cmap.run.stderr_tail[-2000:])
        if cmap.outside_copy:
            return finish(2, "dyetb could not run: the tests import these files from outside the working copy "
                             "(an installed copy?), so breaks would not be seen: %s" % ", ".join(cmap.outside_copy))

        # tests of the files whose import at collection runs a changed line
        # that a test runs judge it too
        cmap.graph, cmap.credit = graph, {}
        cmap.map_clock = mclock
        _credit_importers(cmap.lines, models, graph, cmap.clean, cmap.credit, deadline=deadline)
        report["judges_from_imports"] = sum(len(ts) for per in cmap.credit.values() for ts in per.values())

        # ---- screening: only the tests that reach changed lines ---------------
        t_mark = time.perf_counter()
        pg.phase("screening for flaky tests")
        stmt = _stmt_lines(models, changes, deadline)
        judges = set()
        for rel, sls in stmt.items():
            budget.check(deadline, "choosing the tests to screen")
            if early is not None:       # no judges for a line that is settled or has nothing to break
                sls = sls & early.to_judge(rel, cmap.covered_lines(rel))
            for sl in sls:
                judges |= cmap.tests_for(rel, sl)
        if suite is not None:
            judges.update(cmap.clean)
        set_aside.update({t: "first run (coverage map) on unchanged code: %s" % cmap.clean[t]["outcome"]
                          for t in judges if t in cmap.clean and cmap.clean[t]["outcome"] != "passed" and t not in set_aside})
        aside_cov = {}
        for rel, per in cmap.lines.items():
            for ln, ts in per.items():
                for t in ts & set(set_aside):
                    aside_cov.setdefault(rel, {}).setdefault(ln, set()).add(t)
        # a test the per-test timeout stopped in the map run is set aside already: running it again in each
        # screening run would only wait for the timeout again
        screen = [] if lazy_screen else sorted(t for t in judges if cmap.clean.get(t, {}).get("outcome") != "timed out")
        # the map run's lines, as they are before screening narrows cmap.lines: screening replaces a line's set
        # rather than changing it, so a shallow copy keeps them (a deep one doubled the map's memory)
        map_lines = {r: dict(per) for r, per in cmap.lines.items()}
        stable_exclusions = None
        if suite is not None:
            stable_exclusions = {t: v["outcome"] for t, v in cmap.clean.items()
                                 if v["outcome"] in ("skipped", "xfailed")}
            report["stable_exclusions"] = stable_exclusions
        if warm:
            wst["judges"] = sorted(screen)
        ok, acov, first = screen_tests(ws, screen, set_aside, list(changes), cmap.lines, deadline, cache, pg,
                                       startup=cmap.startup, durations={t: r.get("duration", 0.0) for t, r in cmap.clean.items()},
                                       fixed=cmap.credit, stable_exclusions=stable_exclusions)
        for rel, per in acov.items():
            for ln, ts in per.items():
                aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
        for rel, per in map_lines.items():     # a set-aside test's lines from the map run count too
            for ln, ts in per.items():
                for t in ts & set(set_aside):
                    aside_cov.setdefault(rel, {}).setdefault(ln, set()).add(t)
        mods = first.pop("__modules__", {}) if first else {}
        if ext is not None:   # outcomes and durations come from the first screening run
            cmap.clean.update({t: v for t, v in first.items()})
            if cmap.run is None:
                class _R:
                    pass
                cmap.run = _R()
                cmap.run.modules = mods
        report["set_aside"] = set_aside
        report["timed_out"] = _timed_out(cmap.clean, set_aside)
        report["screen_runs"] = SCREEN_RUNS
        report["screened_tests"] = len(screen)
        report["screened_from_cross_commit"] = len(cache.from_xc & set(screen))
        report["judges_screened"] = sorted(screen)
        report["screening"] = "lazy (experimental): only tests that judge a verdict" if lazy_screen else "up front"
        report["judges_before_screening"] = len(judges)
        tm["screening_s"] = round(time.perf_counter() - t_mark, 2)
        if warm:
            si = dict(getattr(cache, "screen_info", None) or {})
            wst["screening"] = {**si, "runs": SCREEN_RUNS} if si else {"tests": 0, "to_screen": 0, "from_earlier_commits": 0,
                                                                         "runs": SCREEN_RUNS, "runs_done": SCREEN_RUNS}
            wst["set_aside"] = sorted(t for t in set_aside if t in set(screen))
            pg.end("screening for flaky tests", "%d of %d runs done for %d tests%s" % (
                wst["screening"].get("runs_done", 0), SCREEN_RUNS, wst["screening"].get("to_screen", 0),
                "" if ok else " (the budget ended)"))
        if not ok and getattr(cache, "budget_ended_in", None):
            report["budget_ended_in"] = cache.budget_ended_in
        if not ok and warm:
            si = wst["screening"]
            done_here = si.get("runs_done", 0) - si.get("runs_from_cache", 0)
            per_run = tm["screening_s"] / done_here if done_here else None
            return finish(3, warm_end(False, 0.0, 0, per_run if per_run else
                                      (sum(cmap.clean.get(t, {}).get("duration", 0.0) for t in screen) + cmap.startup))
                          + ("\n  It stopped during %s." % report["budget_ended_in"] if report.get("budget_ended_in") else ""))
        if not ok:
            return finish(3, _setup_unfinished(report, report.get("budget_ended_in") or "flaky-test screening",
                                               "%d tests to screen" % len(screen)))
        if warm:     # the cache is filled; nothing is broken, so nothing is judged
            n_files = wst["map"]["test_files"] or 0
            full = wst["map"]["mapped"] >= n_files
            end_lines = warm_end(full, ran_out=False)
            report["warm"].update({"test_files_mapped": wst["map"]["mapped"], "no_entry": wst.get("no_entry") or {},
                                   "tests_mapped": len(cmap.clean), "tests_screened": len(screen),
                                   "set_aside": len(set_aside), "cross_commit": cache.xc.stats() if cache.xc.on else None})
            fc, sc = minfo.get("from_cache", 0), wst["screening"]
            resumed = []
            if fc and fc < len(wide):
                resumed.append("%d of %d test files were already mapped" % (fc, len(wide)))
            if sc.get("runs_from_cache") and sc.get("runs_from_cache") < SCREEN_RUNS:
                resumed.append("%d of %d screening runs were already done" % (sc["runs_from_cache"], SCREEN_RUNS))
            return finish(0, "dyetb warm: mapped %d tests in %s test files and screened %d (%d set aside) in %.0fs.\n"
                             "%s"
                             "  %s Stored in the cache at %s. No break was tried; this is not a check."
                          % (len(cmap.clean), report["warm"]["test_files_mapped"], len(screen), len(set_aside),
                             time.perf_counter() - t_start,
                             ("  Resumed from a partial cache: %s.\n" % "; ".join(resumed)) if resumed else "",
                             ("The warm-up is complete%s." % ("" if shard is None else " for shard %d of %d" % shard)) if full else
                             _warm_not_full(wst, n_files), cache.dir)
                          + ("" if shard is None else "\n  Merge the shard caches with dyetb warm --merge, then run dyetb warm once "
                             "without --shard: it maps only what no shard mapped.")
                          + ("\n" + end_lines if end_lines else ""))

        # Fork server: later runs start from a process that has already imported
        # pytest and the third-party modules (never the project's own code).
        t_mark = time.perf_counter()
        report["fork_server"] = (early.server if early is not None and early.server is not None else
                                 ws.start_server(cmap.run.modules) if use_fork else {"used": False, "why": "--no-fork"})
        tm["fork_server_s"] = round(time.perf_counter() - t_mark, 2)
        tm["setup_s"] = round(time.perf_counter() - t_start, 2)

        def judges_for(tests):
            ok_ = [t for t in cmap.passing(tests) if t not in set_aside]
            return sorted(ok_, key=lambda t: (cmap.clean.get(t, {}).get("duration", 0.0), t))   # fastest first

        files_report, todo, filtered = {}, [], {}
        for rel, lines in changes.items():
            budget.check(deadline, "choosing the breaks")
            m = models[rel]
            seen = set()   # a statement spanning several changed lines is counted once in the lists
            covered = cmap.covered_lines(rel)
            fr = {"changed": changed_count[rel], "executable": 0, "reached": [], "unreached": [], "import_only": [],
                  "only_failing_tests": []}
            for ln in lines:
                node = m.stmt_at(ln)
                # declarations (def, class, import) run at import time; they are not test goals
                if node is None or isinstance(node, DECLARATIONS):
                    continue
                sl = node.lineno
                first_line_of_stmt = id(node) not in seen
                seen.add(id(node))
                fr["executable"] += 1
                why = m.arid_reason(node)
                if why:  # not worth a test whether or not a test runs it (TSE §2: eligible = covered and not arid)
                    filtered[why] = filtered.get(why, 0) + 1        # counted per changed line
                    fr.setdefault("filtered", {})[ln] = why
                    continue
                if early is not None and (rel, ln) in early.done:
                    fr["reached"].append(ln)
                    continue
                passing = judges_for(cmap.tests_for(rel, sl))
                if not passing:
                    if sl in aside_cov.get(rel, {}):
                        key = "only_set_aside_tests"
                    elif sl in cmap.import_only.get(rel, set()):
                        key = "import_only"
                    else:
                        key = "unreached"
                    if first_line_of_stmt:
                        fr.setdefault(key, []).append(sl)
                    continue
                b, why = m.break_for_line(ln, covered)
                if b is None:     # such a line is filtered or has nothing to break, not "reached"
                    if why.startswith("filtered:"):
                        r = why.split(":", 1)[1]
                        filtered[r] = filtered.get(r, 0) + 1
                        fr.setdefault("filtered", {})[ln] = r
                    else:
                        fr.setdefault("nothing_to_break", []).append(ln)
                    continue
                fr["reached"].append(ln)
                todo.append((b, passing))
            files_report[rel] = fr
        for rel, n in no_code.items():
            files_report[rel] = {"changed": n, "executable": 0, "reached": [], "unreached": [], "import_only": [],
                                 "only_failing_tests": []}
        report["files"] = files_report
        report["filtered_lines_by_rule"] = filtered

        # Order under the budget: seeded from content, so the cut-off does not pick the sample.
        todo.sort(key=lambda bt: hashlib.sha256(bt[0].id.encode()).hexdigest())
        if ev is not None and ev.ix is not None:
            todo = [x[::2] for x in by_worth(cmap)([(b, models[b.file].stmt_at(b.line), ts) for b, ts in todo])]
        breaks, not_tried = list(early.done.values()) if early else [], 0
        ctx["breaks"] = breaks
        pg.phase("breaking", "%d breaks" % len(todo))

        if suite is not None:
            # Nightly audits need every test and every repeatable catcher, not PR display caps.
            _categorize(files_report, models, changes)
            return finish(suite.process(ws, models, todo, report, deadline))

        def run_break(b, tests, prior=()):
            if early is not None and b.id in early.tests:
                return early.again(b, tests, prior)
            r = judge_break(b, tests, prior, cmap)
            if r["status"] in JUDGED and "first_verdict_s" not in tm:
                tm["first_verdict_s"] = round(time.perf_counter() - t_start, 2)
                report["first_verdict"] = {"pytest_runs": len(ws.counts), "test_runs": sum(ws.counts)}
            return r

        tests_of = dict(early.tests) if early else {}
        t_mark = time.perf_counter()
        for b, tests in todo:
            if time.perf_counter() >= deadline:
                files_report[b.file].setdefault("not_tried_budget", []).append(b.line)
                continue
            tests_of[b.id] = (b, tests)
            breaks.append(run_break(b, tests))

        def rejudge():
            # breaks caught earlier by a test set aside later are judged again without it
            changed = True
            while changed:
                changed = False
                for i, x in enumerate(breaks):
                    if x["status"] == "caught" and any(k in set_aside for k in x["caught_by"]) and x["id"] in tests_of:
                        b, tests = tests_of[x["id"]]
                        breaks[i] = {**run_break(b, tests, _prior(x)), "rejudged": True}
                        changed = True
        rejudge()
        if lazy_screen:
            _lazy_screen(report, ws, models, changes, cmap, breaks, tests_of, set_aside, aside_cov, deadline,
                         cache, pg, run_break, judges_for, rejudge)
        tm["breaking_s"] = round(time.perf_counter() - t_mark, 2)

        # ---- widening: no negative verdict from the narrow set alone ------------
        t_mark = time.perf_counter()
        (_widen_ordered if ordered_widen else _widen)(report, ws, models, changes, cmap, narrow, wide, dist, breaks, tests_of, files_report, set_aside,
               aside_cov, deadline, cache, pg, run_break, judges_for, rejudge, ext)
        tm["widening_s"] = round(time.perf_counter() - t_mark, 2)

        t_mark = time.perf_counter()
        _callers_of_function(report, ws, models, changes, cmap, breaks, tests_of, set_aside, aside_cov, deadline,
                             cache, pg, run_break, judges_for, rejudge)
        _subprocess_tests(report, ws, models, changes, cmap, breaks, tests_of, set_aside, aside_cov, deadline,
                          cache, pg, run_break, judges_for, rejudge, narrow)
        _survivor_guard(report, ws, models, changes, cmap, breaks, files_report, set_aside, aside_cov, deadline,
                        cache, pg, judges_for, rejudge)
        if ev is not None and ev.mode == "current":
            def screen(ts):
                return screen_tests(ws, ts, set_aside, list(changes), cmap.lines, deadline, cache, pg, startup=cmap.startup,
                                    durations={t: r.get("duration", 0.0) for t, r in cmap.clean.items()}, fixed=cmap.credit)[0]
            indexed.complete(report, ws, ev, models, cmap, breaks, tests_of, set_aside, deadline, pg, run_break, judges_for, screen,
                             lambda ts: per_break_timeout(ts, cmap))
            rejudge()
        tm["survivor_checks_s"] = round(time.perf_counter() - t_mark, 2)
        report["cross_commit"] = cache.xc.stats() if cache.xc.on else None
        _not_judged_uncollected(report, graph if not full else None, changes, breaks, files_report)
        _not_judged_deferred(report, graph if not full else None, changes, breaks, files_report)
        partly = [x for x in breaks if not x.get("complete")]
        _not_judged_map(report, graph if not full else None, changes, partly, files_report)
        _not_certain_dynamic(report, graph if not full else None, changes, partly, cmap)
        for x in breaks:
            if x["status"] == "only set-aside tests":
                files_report[x["file"]]["reached"].remove(x["line"]) if x["line"] in files_report[x["file"]]["reached"] else None
                files_report[x["file"]].setdefault("only_set_aside_tests", []).append(x["line"])
        # not judged: a test that runs the line was set aside while judging its break
        report["not_judged_unreliable"] = []
        for x in breaks:
            if x["status"] == UNRELIABLE:
                fr = files_report[x["file"]]
                if x["line"] in fr["reached"]:
                    fr["reached"].remove(x["line"])
                fr.setdefault("not_judged_unreliable", []).append(x["line"])
                report["not_judged_unreliable"].append({k: x.get(k) for k in ("id", "file", "line", "func", "description",
                                                                             "unreliable_tests", "aside_cap")})
        # breaks the budget cut short are not tried, never verdicts
        for x in breaks:
            if x["status"] == NOT_TRIED:
                files_report[x["file"]].setdefault("not_tried_budget", []).append(x["line"])
        breaks = [x for x in breaks if x["status"] != NOT_TRIED]
        for fr in files_report.values():
            if fr.get("not_tried_budget"):
                fr["not_tried_budget"] = sorted(set(fr["not_tried_budget"]))
        not_tried = sum(len(fr.get("not_tried_budget", [])) for fr in files_report.values())
        report["breaks"] = breaks
        give_verdicts(breaks)
        # unstable breaks are findings too, labelled, in the same order as the others
        survivors = [x for x in breaks if x["status"] in ("survived", "unstable")]
        _merge_nested(survivors, models)      # one finding when an outer and inner break have the same effect
        survivors = [x for x in survivors if not x.get("same_effect_as")]
        _categorize(files_report, models, changes)
        marked = marks.not_useful_ids(root)
        shown = [x for x in survivors if x["id"] not in marked]
        report["marked_hidden"] = [x["id"] for x in survivors if x["id"] in marked]
        n_files = len(changes)
        cap = cap_factor * n_files
        over_cap = []
        if len(shown) > cap:
            rng = random.Random(int(hashlib.sha256("|".join(sorted(x["id"] for x in shown)).encode()).hexdigest()[:16], 16))
            keep = set(x["id"] for x in rng.sample(shown, cap))
            over_cap = [x["id"] for x in shown if x["id"] not in keep]
            shown = [x for x in shown if x["id"] in keep]
        shown.sort(key=lambda x: (x["file"], x["line"]))
        for x in shown:     # "not certain": checked against part of the tests that could notice it
            x["certain"] = not x.get("checked_against")
        report["findings"] = shown
        report["findings_count"] = {"certain": sum(1 for x in shown if x["certain"]),
                                    "not_certain": sum(1 for x in shown if not x["certain"])}
        _attach_tasks(report, root, tasks_dir)
        report["cap"] = {"rule": "%d x changed files (TSE §2.3)" % cap_factor, "value": cap, "over_cap_not_shown": over_cap}
        report["budget"] = {"budget_s": budget_s, "used_s": round(time.perf_counter() - t_start, 2),
                            "map_spent_s": round(mclock.spent, 2), "map_allowance_s": round(mclock.allowance, 2),
                            "breaks_possible": len(todo) + (len(early.done) if early else 0) + report.get("widening", {}).get("new_breaks", 0),
                            "breaks_tried": len(breaks), "breaks_not_tried": not_tried}
        report["cache"].update({"hits": cache.hits, "misses": cache.misses,
                                "warm": cache.misses == 0 and cache.hits > 0})
        # a check the budget cut short is not a pass
        incomplete = bool(not_tried) or bool((report.get("not_judged_map") or {}).get("lines")) \
            or not (report.get("widening") or {}).get("complete", True) \
            or not (report.get("callers_check") or {}).get("complete", True) \
            or not (report.get("subprocess_check") or {}).get("complete", True) \
            or not (report.get("survivor_guard") or {}).get("complete", True)
        report["budget_ran_out"] = incomplete
        blocked = report["not_judged_unreliable"] or (report.get("not_judged_uncollected") or {}).get("lines") \
            or (report.get("not_judged_deferred") or {}).get("lines") \
            or (report.get("not_judged_map") or {}).get("lines")
        code = 1 if shown else (BUDGET if incomplete else (NOTHING_JUDGED if blocked else 0))
        if not any(x["status"] in JUDGED for x in breaks):     # a check that judged nothing is never reported as a pass
            code = BUDGET if incomplete else NOTHING_JUDGED
            report["nothing_judged"] = ("the coverage map was not complete when its share of the budget ended"
                                        if incomplete and not not_tried and (report.get("not_judged_map") or {}).get("lines")
                                        else "the budget ran out before the first break" if incomplete
                                        else "every break tried had a test set aside as unreliable"
                                        if report["not_judged_unreliable"]
                                        else "test files that import the changed code failed to collect"
                                        if (report.get("not_judged_uncollected") or {}).get("lines")
                                        else "test files that import the changed code were deferred and are not mapped yet"
                                        if (report.get("not_judged_deferred") or {}).get("lines")
                                        else "the coverage map was not complete when its share of the budget ended"
                                        if (report.get("not_judged_map") or {}).get("lines")
                                        else "no changed line has a test that can judge a break")
        if ws.server_dropped:
            report["fork_server"] = {**report.get("fork_server", {}), "dropped": ws.server_dropped}
        tm["total_s"] = round(time.perf_counter() - t_start, 2)
        report["exit"] = code
        note = keep_note(ws, code, report)
        note_invalid()
        _print_report(report, out)
        if note:
            print(note, file=out)
        _write_json(json_path, report)
        return code
    except budget.BudgetEnded as e:     # a phase found the budget ended (budget.py)
        if isinstance(e, resources.ResourceEnded):      # disk, memory, a stop signal: run_check reports it
            ws.keep_logs = True
            _mapped_so_far()
            raise
        report["budget_ended_in"] = e.phase
        pg.note("the budget ended during %s" % e.phase)
        if warm:
            return finish(3, warm_end(False) + "\n  It stopped during %s." % e.phase)
        return finish(3, _setup_unfinished(report, e.phase, "the budget ended during this phase"))
    except Exception as e:     # an internal error keeps the logs and says where
        if resources.diagnose(e) is not None:       # a failed write on a full disk, a MemoryError: run_check reports it
            ws.keep_logs = True
            _mapped_so_far()
            raise
        note_crash(ws, e)
        raise
    finally:
        ws.close()


def _prior(x):
    """Tests of an earlier judging of break x that a re-judging must remember."""
    return [k for k in x.get("caught_by", []) if not k.startswith("<")] + list(x.get("aside_here") or [])


def _unreliable_merge(x, r):
    """A survivor judged again with more tests (widening): a judge set aside while doing so makes it
    not judged; one not judged stays so unless the new tests catch it."""
    if x["status"] == "unstable":
        return x
    if r["status"] == UNRELIABLE or x["status"] == UNRELIABLE:
        cap = x.get("aside_cap") or r.get("aside_cap")
        return {**x, "status": UNRELIABLE, "caught_by": [], "aside_cap": cap,
                "unreliable_tests": sorted(set(x.get("unreliable_tests") or []) | set(r.get("unreliable_tests") or []))}
    return x


def _ids_mismatch(stray):
    return ("dyetb could not run: pytest names its tests from another folder than the one dyetb was given\n"
            "  (for example %s), so dyetb cannot tell which test is in which file.\n"
            "  pytest's rootdir is probably a subfolder with its own pytest configuration.\n"
            "  Fix: run dyetb on that folder (for example `dyetb check <subfolder>`), or add a pytest\n"
            "  configuration at the top of the repo." % stray[0])


def _ended_early(report, phase, t_start, json_path, out, warm):
    """The budget ended before the repo was copied (reading the changed files): exit 3, naming the phase."""
    report.update({"exit": 3, "budget_ended_in": phase, "setup_unfinished": {"phase": phase, "detail": "the budget ended"},
                   "timing": {"total_s": round(time.perf_counter() - t_start, 2)}})
    print("dyetb %s: the %.0f s budget ended during %s, before any test ran.\n"
          "  Give more time with --budget. No break was tried; this is not a check." % (
              "warm" if warm else "check", report["budget_s"], phase), file=out)
    print("\n" + FOOTER, file=out)
    _write_json(json_path, report)
    return 3


def _setup_unfinished(report, what, detail):
    report["setup_unfinished"] = {"phase": what, "detail": detail}
    t = report["timing"]
    n = ((report.get("index") or {}).get("early") or {}).get("detected")
    so_far = "so only %d breaks were judged, by tests the index suggested; each was detected" % n if n else "so no break was tried"
    return ("dyetb check: setup did not finish within the %.0f s budget, %s.\n"
            "  It stopped during %s (%s).\n"
            "  %s\n"
            "  Give more time with --budget (e.g. --budget 30m).\n"
            "  Time so far: %s" % (report["budget_s"], so_far, what, detail,
                                   "Finished parts are cached: running dyetb check again continues from there."
                                   if (report.get("cache") or {}).get("enabled") else "The cache is off (--no-cache), so a new run starts again.",
                                   ", ".join("%s %.0f s" % (k[:-2].replace("_", " "), v) for k, v in t.items() if k.endswith("_s"))))


def _widen(report, ws, models, changes, cmap, narrow, wide, dist, breaks, tests_of, files_report, set_aside,
           aside_cov, deadline, cache, pg, run_break, judges_for, rejudge, ext):
    """Re-check every negative verdict (a survivor, or a line no test runs) against the wider set:
    tests in files that import the changed module directly or through other modules, plus tests
    that cached coverage says reach the line. A catch found there "rescues" the narrow verdict."""
    surv_before = [x for x in breaks if x["status"] in ("survived", "unstable")]
    neg_before = {rel: sorted(set(f["unreached"]) | set(f["import_only"]) | set(f.get("only_set_aside_tests", [])))
                  for rel, f in files_report.items()}
    n_neg_before = sum(len(v) for v in neg_before.values())
    w = {"survivors_before": len(surv_before), "survivors_after": len(surv_before),
         "lines_no_test_before": n_neg_before, "lines_no_test_after": n_neg_before,
         "rescued": [], "lines_reached_by_wider": [], "new_breaks": 0, "complete": True}
    report["widening"] = w
    if narrow is None:          # --full: the whole suite was mapped; nothing wider exists
        w["complete"] = True
        w["note"] = "full mode: every test was already in the map"
        return
    if not surv_before and not n_neg_before:
        w["note"] = "nothing to widen: no survivors and no unreached lines"
        return
    extra = [f for f in wide if f not in set(narrow)]
    if ext is not None:      # the existing coverage stood in for the narrow map: widen over every importer
        extra = list(wide)
    w["wide_test_files"] = len(wide)
    w["extra_test_files"] = len(extra)
    pg.phase("widening", "%d survivors and %d unreached lines, checked against %d more test files"
             % (len(surv_before), n_neg_before, len(extra)))
    clock = getattr(cmap, "map_clock", None) or _MapClock(float("inf"), deadline)
    wmap, winfo = clock.run(map_files, ws, extra, list(changes), clock.until(), cache, pg, label="wider map")
    w["map"] = winfo
    w["complete"] = winfo["complete"]
    w["unmapped_files"] = list(winfo.get("unmapped") or [])
    if w["unmapped_files"]:
        w["stopped_by"] = clock.stopped_by()
    mapped_files = len(narrow) + winfo["files_mapped"]
    for t, r in wmap.clean.items():
        cmap.clean.setdefault(t, r)
    wcredit = {}      # judges credited from the import graph
    _credit_importers(wmap.lines, models, getattr(cmap, "graph", None), wmap.clean, wcredit, also=cmap.lines)
    # new judges: wider tests that run a line with a negative verdict
    targets = {(x["file"], models[x["file"]].stmt_start(x["line"])) for x in surv_before}
    targets |= {(rel, ln) for rel, ls in neg_before.items() for ln in ls}
    new_j = set()
    for rel, ln in targets:
        new_j |= {t for t in wmap.tests_for(rel, ln) if t not in cmap.tests_for(rel, ln)}
    for t in list(new_j):
        if wmap.clean.get(t, {}).get("outcome") != "passed":
            set_aside.setdefault(t, "first run (wider coverage map) on unchanged code: %s"
                                 % wmap.clean.get(t, {}).get("outcome"))
    wlines = wmap.lines
    wmap_lines = {r: {ln: set(ts) for ln, ts in per.items()} for r, per in wlines.items()}
    ok, acov, _ = screen_tests(ws, sorted(new_j), set_aside, list(changes), wlines, deadline, cache, pg,
                               startup=wmap.startup, durations={t: r.get("duration", 0.0) for t, r in wmap.clean.items()},
                               fixed=wcredit)
    w["judges_screened"] = sorted(new_j)
    for rel, per in acov.items():
        for ln, ts in per.items():
            aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
    for rel, per in wmap_lines.items():
        for ln, ts in per.items():
            for t in ts & set(set_aside):
                aside_cov.setdefault(rel, {}).setdefault(ln, set()).add(t)
    if not ok:
        w["complete"] = False
    # merge the wider map into the map used for judging
    for rel, per in wlines.items():
        dst = cmap.lines.setdefault(rel, {})
        for ln, ts in per.items():
            had = dst.get(ln)     # replaced, not changed in place: line sets may be shared (_credit_importers)
            dst[ln] = set(ts) if had is None else had | ts

    # 1. survivors (and breaks not judged for an unreliable test): run again with the new judges only
    for i, x in enumerate(breaks):
        if x["status"] not in ("survived", "unstable", UNRELIABLE):
            continue
        sl = models[x["file"]].stmt_start(x["line"])
        more = [t for t in judges_for(wlines.get(x["file"], {}).get(sl, set())) if t not in x.get("results", {})]
        if not more or time.perf_counter() >= deadline:
            continue
        b, tests = tests_of[x["id"]]
        r = run_break(b, more)
        if r["status"] == NOT_TRIED:
            w["complete"] = False
            continue
        if r["status"] == "caught":
            tests_of[x["id"]] = (b, sorted(set(tests) | set(more)))
            breaks[i] = {**r, "rescued_by_widening": True, "narrow_tests_run": x["tests_run"],
                         "tests_run": x["tests_run"] + r["tests_run"]}
            w["rescued"].append({"id": x["id"], "file": x["file"], "line": x["line"], "caught_by": r["caught_by"]})
        elif r["status"] == "unstable" and x["status"] == "survived":
            # the same rule as for any judge: a kill that does not repeat is "unstable", never "no test noticed"
            breaks[i] = {**r, "unstable_by_widening": True, "narrow_tests_run": x["tests_run"],
                         "tests_run": x["tests_run"] + r["tests_run"], "results": {**x.get("results", {}), **r["results"]}}
        else:
            breaks[i] = _unreliable_merge({**x, "results": {**x.get("results", {}), **r["results"]},
                                           "tests_run": x["tests_run"] + r["tests_run"], "wider_tests_run": r["tests_run"]}, r)
    # 2. lines no test ran in the narrow map, now reached by a wider test: break them now
    #    (each changed line of the statement, as the narrow pass does)
    for rel, ls in neg_before.items():
        m = models[rel]
        fr = files_report[rel]
        covered = cmap.covered_lines(rel)
        for sl in ls:
            js = judges_for(cmap.tests_for(rel, sl))
            if not js:
                continue
            for key in ("unreached", "import_only", "only_set_aside_tests"):
                if sl in fr.get(key, []):
                    fr[key].remove(sl)
            w["lines_reached_by_wider"].append({"file": rel, "line": sl, "tests": len(js)})
            for ln in [x for x in changes[rel] if m.stmt_start(x) == sl]:
                if time.perf_counter() >= deadline:
                    fr["reached"].append(ln)
                    fr.setdefault("not_tried_budget", []).append(ln)
                    continue
                b, why = m.break_for_line(ln, covered)
                if b is None:     # filtered or nothing to break, not "reached"
                    if why.startswith("filtered:"):
                        r_ = why.split(":", 1)[1]
                        fr.setdefault("filtered", {})[ln] = r_
                        report["filtered_lines_by_rule"][r_] = report["filtered_lines_by_rule"].get(r_, 0) + 1
                    else:
                        fr.setdefault("nothing_to_break", []).append(ln)
                    continue
                fr["reached"].append(ln)
                w["new_breaks"] += 1
                tests_of[b.id] = (b, js)
                breaks.append({**run_break(b, js), "found_by_widening": True})
    # 3. lines still without a judge: the same three labels as the narrow pass, now on all the evidence
    for rel, ls in neg_before.items():
        fr = files_report[rel]
        for sl in ls:
            if sl in fr["reached"] or (rel, sl) in {(d["file"], d["line"]) for d in w["lines_reached_by_wider"]}:
                continue
            for key in ("unreached", "import_only", "only_set_aside_tests"):
                if sl in fr.get(key, []):
                    fr[key].remove(sl)
            if sl in aside_cov.get(rel, {}):
                key = "only_set_aside_tests"
            elif sl in cmap.import_only.get(rel, set()) or sl in wmap.import_only.get(rel, set()):
                key = "import_only"
            else:
                key = "unreached"
            fr.setdefault(key, []).append(sl)
    rejudge()
    w["survivors_after"] = sum(1 for x in breaks if x["status"] in ("survived", "unstable"))
    w["lines_no_test_after"] = sum(len(f["unreached"]) + len(f["import_only"]) + len(f.get("only_set_aside_tests", []))
                                   for f in files_report.values())
    if not w["complete"]:
        _unreached_budget(files_report)
        pct = _map_pct(mapped_files, len(wide))
        label = "checked against the tests in %d of %d test files that import this code (%d%% of the map); the others " \
                "were not run before %s" % (mapped_files, len(wide), pct, _wider_end(w))
        w["label"], w["map_percent"] = label, pct
        for x in breaks:
            if x["status"] in ("survived", "unstable"):
                x["checked_against"], x["map_percent"] = label, pct
    pg.note("widening: survivors %d -> %d, lines no test runs %d -> %d%s"
            % (w["survivors_before"], w["survivors_after"], w["lines_no_test_before"], w["lines_no_test_after"],
               "" if w["complete"] else " (%s ended: %s)" % ("mapping share" if w.get("stopped_by") == "share" else "budget",
                                                              w.get("label", ""))))


def _enclosing_def(m, line):
    """The innermost function whose body holds the statement at `line`, or None (module level)."""
    node = m.stmt_at(line)
    while node is not None and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        node = m.parent.get(node)
    return node


def _callers_of_function(report, ws, models, changes, cmap, breaks, tests_of, set_aside, aside_cov, deadline,
                         cache, pg, run_break, judges_for, rejudge):
    """A survivor may sit in a function whose body one test runs only on its first call (lazy
    one-time initialisation into module state): the coverage map credits those lines to that test
    alone, and each break runs in a fresh process where the state is unset again. So every other
    test that the map says runs any line of the same function is run against the break too, after
    screening the ones not screened yet (as the wider judges are). A catch rescues the verdict. A
    break outside any function is skipped."""
    surv = [i for i, x in enumerate(breaks) if x["status"] in ("survived", "unstable") and x["id"] in tests_of]
    w = {"survivors_before": len(surv), "survivors_after": len(surv), "rescued": [], "complete": True}
    report["callers_check"] = w
    found_by = {}
    for i in surv:
        x = breaks[i]
        fn = _enclosing_def(models[x["file"]], x["line"])
        if fn is None:
            continue
        found = set()
        for ln in range(fn.lineno, fn.end_lineno + 1):
            found |= cmap.tests_for(x["file"], ln)
        found_by[i] = found
    wanted = {i: [t for t in judges_for(found) if t not in breaks[i].get("results", {})] for i, found in found_by.items()}
    wanted = {i: ts for i, ts in wanted.items() if ts}
    if not wanted:
        w["note"] = "no survivor has another test that runs its function"
        return
    screened = set(report.get("judges_screened", [])) | set((report.get("widening") or {}).get("judges_screened", []))
    fresh = sorted({t for ts in wanted.values() for t in ts} - screened)
    if fresh:
        pg.phase("callers", "%d tests that run the functions of %d survivors, screened first" % (len(fresh), len(wanted)))
        ok, acov, _ = screen_tests(ws, fresh, set_aside, list(changes), cmap.lines, deadline, cache, pg,
                                   startup=cmap.startup, durations={t: r.get("duration", 0.0) for t, r in cmap.clean.items()},
                                   fixed=getattr(cmap, "credit", None))
        for rel, per in acov.items():
            for ln, ts in per.items():
                aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
        if not ok:      # a test not screened is not judged
            w["complete"] = False
            wanted = {i: [t for t in judges_for(found_by[i]) if t not in breaks[i].get("results", {}) and t not in fresh]
                      for i in wanted}
            wanted = {i: ts for i, ts in wanted.items() if ts}
    for i in sorted(wanted):
        x = breaks[i]
        if time.perf_counter() >= deadline:
            w["complete"] = False
            continue
        b, tests = tests_of[x["id"]]
        more = wanted[i]
        r = run_break(b, more)
        if r["status"] == NOT_TRIED:
            w["complete"] = False
            continue
        if r["status"] == "caught":
            tests_of[x["id"]] = (b, sorted(set(tests) | set(more)))
            breaks[i] = {**r, "rescued_by_callers": True, "narrow_tests_run": x["tests_run"],
                         "tests_run": x["tests_run"] + r["tests_run"]}
            w["rescued"].append({"id": x["id"], "file": x["file"], "line": x["line"], "caught_by": r["caught_by"]})
        elif r["status"] == "unstable" and x["status"] == "survived":
            # the same rule as for any judge: a kill that does not repeat is "unstable", never "no test noticed"
            breaks[i] = {**r, "unstable_by_callers_tests": True, "narrow_tests_run": x["tests_run"],
                         "tests_run": x["tests_run"] + r["tests_run"], "results": {**x.get("results", {}), **r["results"]}}
        else:
            breaks[i] = _unreliable_merge({**x, "results": {**x.get("results", {}), **r["results"]},
                                           "tests_run": x["tests_run"] + r["tests_run"], "callers_tests_run": r["tests_run"]}, r)
    rejudge()
    w["survivors_after"] = sum(1 for x in breaks if x["status"] in ("survived", "unstable"))
    if not w["complete"]:
        for i in wanted:
            if breaks[i]["status"] in ("survived", "unstable"):
                breaks[i]["checked_against"] = (breaks[i].get("checked_against", "") + "; " if breaks[i].get("checked_against") else "") + \
                    "the other tests that run its function could not all be checked within the budget"
    if w["rescued"]:
        pg.note("callers: survivors %d -> %d (rescued by tests that run the same function: %d)"
                % (w["survivors_before"], w["survivors_after"], len(w["rescued"])))


_CHILD_PROCESS = {("subprocess", n) for n in ("run", "Popen", "call", "check_call", "check_output")} | {("os", "system"), ("os", "popen")}


def _subprocess_test_names(src):
    """Test functions that start a child Python process (subprocess.run/Popen/call/check_call/
    check_output, os.system, os.popen, or name sys.executable), directly or through a helper in the same
    file: a function is spawning if its body does that, or calls a spawning function by plain name
    (module-level) or as self.name / cls.name (a method of its class), to a fixpoint. Returns the
    spawning test_* functions and test_* methods of Test* classes as "func" or "Class::func"."""
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        return []

    def child_process(fn):
        for n in ast.walk(fn):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                if (n.value.id, n.attr) in _CHILD_PROCESS or (n.value.id, n.attr) == ("sys", "executable"):
                    return True
        return False

    # (class or None, name) -> def node, in file order
    defs = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs[(None, node.name)] = node
        elif isinstance(node, ast.ClassDef):
            for m in node.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defs[(node.name, m.name)] = m

    def callees(fn, cls):
        for n in ast.walk(fn):
            f = n.func if isinstance(n, ast.Call) else None
            if isinstance(f, ast.Name) and (None, f.id) in defs:
                yield (None, f.id)
            elif (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("self", "cls")
                  and cls and (cls, f.attr) in defs):
                yield (cls, f.attr)

    spawning = {k for k, fn in defs.items() if child_process(fn)}
    grew = True
    while grew:
        grew = False
        for k, fn in defs.items():
            if k not in spawning and any(c in spawning for c in callees(fn, k[0])):
                spawning.add(k)
                grew = True

    out = []
    for cls, name in defs:
        if (cls, name) not in spawning or not name.startswith("test_"):
            continue
        if cls is None:
            out.append(name)
        elif cls.startswith("Test"):
            out.append(cls + "::" + name)
    return out


def _subprocess_tests(report, ws, models, changes, cmap, breaks, tests_of, set_aside, aside_cov, deadline,
                      cache, pg, run_break, judges_for, rejudge, narrow):
    """A test that runs the code in a child Python process is not credited with the lines it runs
    there: the coverage map sees only the test's own process, and each break is written to the
    private copy that children inherit. So a survivor may be noticed only by such a test, which was
    never run against it. Every such test of the narrow set (every test file if --full) is run against
    the survivors it has not judged yet, after screening the ones not screened yet (as the callers
    step does). A catch rescues the verdict. No such test: nothing is screened and no report key is added."""
    files = sorted(narrow) if narrow is not None else sorted({n.split("::", 1)[0] for n in cmap.clean})
    by_base = {}
    for n in cmap.clean:
        by_base.setdefault(n.split("[", 1)[0], []).append(n)
    sub = set()
    for rel in files:
        try:
            with open(ws.path(rel), encoding="utf-8") as fh:
                src = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for qn in _subprocess_test_names(src):
            sub.update(by_base.get(rel + "::" + qn, []))
    sub = sorted(t for t in sub if t in cmap.clean)
    if not sub:
        return
    surv = [i for i, x in enumerate(breaks) if x["status"] in ("survived", "unstable") and x["id"] in tests_of
            and x["file"] in changes]
    w = {"tests": len(sub), "survivors_before": len(surv), "survivors_after": len(surv), "rescued": [], "complete": True}
    report["subprocess_check"] = w
    wanted = {i: [t for t in judges_for(sub) if t not in breaks[i].get("results", {})] for i in surv}
    wanted = {i: ts for i, ts in wanted.items() if ts}
    if not wanted:
        w["note"] = "no survivor has a subprocess test that has not judged it already"
        return
    screened = set(report.get("judges_screened", [])) | set((report.get("widening") or {}).get("judges_screened", []))
    fresh = sorted({t for ts in wanted.values() for t in ts} - screened)
    if fresh:
        pg.phase("subprocess tests", "%d tests that run code in a child process, screened first" % len(fresh))
        ok, acov, _ = screen_tests(ws, fresh, set_aside, list(changes), cmap.lines, deadline, cache, pg,
                                   startup=cmap.startup, durations={t: r.get("duration", 0.0) for t, r in cmap.clean.items()},
                                   fixed=getattr(cmap, "credit", None))
        for rel, per in acov.items():
            for ln, ts in per.items():
                aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
        if not ok:      # a test not screened is not judged
            w["complete"] = False
            wanted = {i: [t for t in judges_for(sub) if t not in breaks[i].get("results", {}) and t not in fresh]
                      for i in wanted}
            wanted = {i: ts for i, ts in wanted.items() if ts}
    for i in sorted(wanted):
        x = breaks[i]
        if time.perf_counter() >= deadline:
            w["complete"] = False
            continue
        b, tests = tests_of[x["id"]]
        more = wanted[i]
        r = run_break(b, more)
        if r["status"] == NOT_TRIED:
            w["complete"] = False
            continue
        if r["status"] == "caught":
            tests_of[x["id"]] = (b, sorted(set(tests) | set(more)))
            breaks[i] = {**r, "rescued_by_subprocess_tests": True, "narrow_tests_run": x["tests_run"],
                         "tests_run": x["tests_run"] + r["tests_run"]}
            w["rescued"].append({"id": x["id"], "file": x["file"], "line": x["line"], "caught_by": r["caught_by"]})
        elif r["status"] == "unstable" and x["status"] == "survived":
            # the same rule as for any judge: a kill that does not repeat is "unstable", never "no test noticed"
            breaks[i] = {**r, "unstable_by_subprocess_tests": True, "narrow_tests_run": x["tests_run"],
                         "tests_run": x["tests_run"] + r["tests_run"], "results": {**x.get("results", {}), **r["results"]}}
        else:
            breaks[i] = _unreliable_merge({**x, "results": {**x.get("results", {}), **r["results"]},
                                           "tests_run": x["tests_run"] + r["tests_run"], "subprocess_tests_run": r["tests_run"],
                                           "subprocess_judges": sorted(set(x.get("subprocess_judges", [])) | set(more))}, r)
    rejudge()
    w["survivors_after"] = sum(1 for x in breaks if x["status"] in ("survived", "unstable"))
    if not w["complete"]:
        for i in wanted:
            if breaks[i]["status"] in ("survived", "unstable"):
                breaks[i]["checked_against"] = (breaks[i].get("checked_against", "") + "; " if breaks[i].get("checked_against") else "") + \
                    "the subprocess tests could not all be checked within the budget"
    if w["rescued"]:
        pg.note("subprocess tests: survivors %d -> %d (rescued by tests that run code in a child process: %d)"
                % (w["survivors_before"], w["survivors_after"], len(w["rescued"])))


def _survivor_guard(report, ws, models, changes, cmap, breaks, files_report, set_aside, aside_cov, deadline,
                    cache, pg, judges_for, rejudge):
    """Before a "no test noticed" is reported, the tests behind it whose screening
    came from the cross-commit cache are screened again on this commit (three runs, as always).
    A test that fails a run is set aside; a test that does not run the line in every run no
    longer counts as running it. The verdict is then taken again from the tests that are left."""
    fx = getattr(cache, "from_xc", set())
    surv = [x for x in breaks if x["status"] in ("survived", "unstable")]
    g = sorted({t for x in surv for t in x.get("results", {}) if t in fx})
    report["survivor_guard"] = {"tests": len(g), "complete": True}
    if not g:
        return
    pg.phase("survivor guard", "screening again the %d tests behind %d verdicts (their screening came from an earlier commit)"
             % (len(g), len(surv)))
    durations = {t: r.get("duration", 0.0) for t, r in cmap.clean.items()}
    ok, acov, _ = screen_tests(ws, g, set_aside, list(changes), cmap.lines, deadline, None, pg,
                               startup=cmap.startup, durations=durations, xc=False, fixed=getattr(cmap, "credit", None))
    for rel, per in acov.items():
        for ln, ts in per.items():
            aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
    report["survivor_guard"]["complete"] = ok
    for i, x in enumerate(breaks):
        if x["status"] not in ("survived", "unstable"):
            continue
        if not ok:
            x["checked_against"] = (x.get("checked_against", "") + "; " if x.get("checked_against") else "") + \
                "the tests behind it could not all be screened again within the budget"
            continue
        sl = models[x["file"]].stmt_start(x["line"])
        now = set(judges_for(cmap.tests_for(x["file"], sl)))
        # a child-process judge runs the line where the coverage map cannot see it: it stays while not set aside
        now |= {t for t in x.get("subprocess_judges", []) if t not in set_aside}
        kept = {t: o for t, o in x.get("results", {}).items() if t in now}
        if len(kept) == len(x.get("results", {})):
            continue
        if kept:
            breaks[i] = {**x, "results": kept, "tests_run": len(kept), "guard_dropped": len(x["results"]) - len(kept)}
            continue
        fr = files_report[x["file"]]
        if x["line"] in fr["reached"]:
            fr["reached"].remove(x["line"])
        if sl in aside_cov.get(x["file"], {}):
            breaks[i] = {**x, "status": "only set-aside tests", "results": {}}
        else:
            breaks[i] = {**x, "status": "no reliable test", "results": {}}
            fr.setdefault("unreached", []).append(sl)
    rejudge()


def _lazy_screen(report, ws, models, changes, cmap, breaks, tests_of, set_aside, aside_cov, deadline, cache, pg,
                 run_break, judges_for, rejudge):
    """Experimental, off by default. Screen a test only when a verdict rests on it: a test that
    caught a break, and every test that let a break survive. Same runs and rules as up-front screening
    (screen_tests). A break whose judges change is judged again, until every verdict rests on screened
    tests only."""
    screened, rounds, total = set(), 0, 0
    durations = {t: r.get("duration", 0.0) for t, r in cmap.clean.items()}
    while True:
        need = set()
        for x in breaks:
            need |= {k for k in x.get("caught_by", []) if not k.startswith("<")}
            if x["status"] in ("survived", "unstable"):
                need |= set(x.get("results", {}))
        need -= screened | set(set_aside)
        if not need:
            break
        rounds += 1
        total += len(need)
        pg.note("lazy screening, round %d: %d tests" % (rounds, len(need)))
        ok, acov, _ = screen_tests(ws, sorted(need), set_aside, list(changes), cmap.lines, deadline, cache, pg,
                                   startup=cmap.startup, durations=durations, fixed=getattr(cmap, "credit", None))
        for rel, per in acov.items():
            for ln, ts in per.items():
                aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
        screened |= need
        if not ok:
            report["lazy_screening_unfinished"] = True
            break
        for i, x in enumerate(breaks):
            if x["id"] not in tests_of:
                continue
            b, tests = tests_of[x["id"]]
            now = judges_for(cmap.tests_for(x["file"], models[x["file"]].stmt_start(x["line"])))
            if set(now) == set(tests):
                continue
            tests_of[x["id"]] = (b, now)
            killers = [k for k in x.get("caught_by", []) if not k.startswith("<")]
            if x["status"] == "caught" and killers and all(k in now for k in killers):
                continue
            if x["status"] == "survived" and now and set(now) <= set(tests):
                continue
            breaks[i] = {**run_break(b, now, _prior(x)), "rejudged": True}
    rejudge()
    report["lazy_screening"] = {"rounds": rounds, "tests_screened": total}


def _shared_dirs(a, b):
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _closeness(test_file, changed, dist):
    """Sort key for the wider set: import distance, then shared folders with a changed file,
    then a file name that names the changed module, then the path."""
    tp = test_file.split("/")
    shared = max((_shared_dirs(tp[:-1], c.split("/")[:-1])
                  for c in changed), default=0)
    named = any(os.path.splitext(os.path.basename(c))[0] in os.path.basename(test_file) for c in changed)
    return (dist.get(test_file, 99), -shared, not named, test_file)


def _widen_ordered(report, ws, models, changes, cmap, narrow, wide, dist, breaks, tests_of, files_report, set_aside,
                   aside_cov, deadline, cache, pg, run_break, judges_for, rejudge, ext):
    """Experimental, off by default. Same verdicts as _widen, but the wider test files are
    mapped closest first, in batches of 1, 2, 4, ... files, and the check stops as soon as every
    negative verdict is settled: a survivor once a wider test catches it, a line once a wider test
    reaches it and every break of it is caught. A verdict still open goes on to the next batch, so a
    negative verdict still needs every wider test file."""
    surv_before = [x for x in breaks if x["status"] in ("survived", "unstable")]
    neg_before = {rel: sorted(set(f["unreached"]) | set(f["import_only"]) | set(f.get("only_set_aside_tests", [])))
                  for rel, f in files_report.items()}
    n_neg_before = sum(len(v) for v in neg_before.values())
    w = {"survivors_before": len(surv_before), "survivors_after": len(surv_before),
         "lines_no_test_before": n_neg_before, "lines_no_test_after": n_neg_before,
         "rescued": [], "lines_reached_by_wider": [], "new_breaks": 0, "complete": True, "ordered": True}
    report["widening"] = w
    if narrow is None:
        w["note"] = "full mode: every test was already in the map"
        return
    if not surv_before and not n_neg_before:
        w["note"] = "nothing to widen: no survivors and no unreached lines"
        return
    extra = [f for f in wide if f not in set(narrow)] if ext is None else list(wide)
    extra.sort(key=lambda f: _closeness(f, list(changes), dist))
    w["wide_test_files"], w["extra_test_files"] = len(wide), len(extra)
    pg.phase("widening", "%d survivors and %d unreached lines, checked against up to %d more test files, closest first"
             % (len(surv_before), n_neg_before, len(extra)))
    open_surv = {x["id"] for x in surv_before}
    open_lines = {(rel, sl) for rel, ls in neg_before.items() for sl in ls}
    wimport = {}
    i, size, mapped, batches, stop_why = 0, 1, 0, 0, "every wider test file was mapped"
    while i < len(extra):
        if not open_surv and not open_lines:
            stop_why = "every negative verdict was settled"
            break
        batch = extra[i:i + size]
        clock = getattr(cmap, "map_clock", None) or _MapClock(float("inf"), deadline)
        bmap, binfo = clock.run(map_files, ws, batch, list(changes), clock.until(), cache, pg,
                                label="wider map %d" % (batches + 1), n_batches=1)
        if not binfo["complete"]:
            w["complete"] = False
            w["unmapped_files"] = list(extra[i:])
            w["stopped_by"] = clock.stopped_by()
            stop_why = "the mapping share of the budget (--map-share)" if w["stopped_by"] == "share" else "budget"
            break
        i += len(batch)
        size *= 2
        batches += 1
        mapped += len(batch)
        for t, r in bmap.clean.items():
            cmap.clean.setdefault(t, r)
        bcredit = {}      # judges credited from the import graph
        _credit_importers(bmap.lines, models, getattr(cmap, "graph", None), bmap.clean, bcredit, also=cmap.lines)
        for rel, v in bmap.import_only.items():
            wimport.setdefault(rel, set()).update(v)
        targets = {(x["file"], models[x["file"]].stmt_start(x["line"])) for x in breaks if x["id"] in open_surv}
        targets |= open_lines
        new_j = set()
        for rel, ln in targets:
            new_j |= set(bmap.tests_for(rel, ln))
        for t in list(new_j):
            if bmap.clean.get(t, {}).get("outcome") != "passed":
                set_aside.setdefault(t, "first run (wider coverage map) on unchanged code: %s" % bmap.clean.get(t, {}).get("outcome"))
        blines = bmap.lines
        raw = {r: {ln: set(ts) for ln, ts in per.items()} for r, per in blines.items()}
        ok, acov, _ = screen_tests(ws, sorted(new_j), set_aside, list(changes), blines, deadline, cache, pg,
                                   startup=bmap.startup, durations={t: r.get("duration", 0.0) for t, r in bmap.clean.items()},
                                   fixed=bcredit)
        for rel, per in acov.items():
            for ln, ts in per.items():
                aside_cov.setdefault(rel, {}).setdefault(ln, set()).update(ts)
        for rel, per in raw.items():
            for ln, ts in per.items():
                for t in ts & set(set_aside):
                    aside_cov.setdefault(rel, {}).setdefault(ln, set()).add(t)
        for rel, per in blines.items():
            dst = cmap.lines.setdefault(rel, {})
            for ln, ts in per.items():
                had = dst.get(ln)     # replaced, not changed in place: line sets may be shared (_credit_importers)
                dst[ln] = set(ts) if had is None else had | ts
        if not ok:
            w["complete"] = False
            stop_why = "budget"
            break
        # survivors: run the break with this batch's judges only
        for j, x in enumerate(breaks):
            if x["id"] not in open_surv:
                continue
            sl = models[x["file"]].stmt_start(x["line"])
            more = [t for t in judges_for(blines.get(x["file"], {}).get(sl, set())) if t not in x.get("results", {})]
            if not more or time.perf_counter() >= deadline:
                continue
            b, tests = tests_of[x["id"]]
            r = run_break(b, more)
            if r["status"] == NOT_TRIED:
                w["complete"] = False
                continue
            tests_of[x["id"]] = (b, sorted(set(tests) | set(more)))
            res = {**x.get("results", {}), **r["results"]}
            if r["status"] == "caught":
                breaks[j] = {**r, "results": res, "tests_run": x["tests_run"] + r["tests_run"],
                             **({"rescued_by_widening": True, "narrow_tests_run": x.get("narrow_tests_run", x["tests_run"])}
                                if not x.get("found_by_widening") else {"found_by_widening": True})}
                if not x.get("found_by_widening"):
                    w["rescued"].append({"id": x["id"], "file": x["file"], "line": x["line"], "caught_by": r["caught_by"]})
                open_surv.discard(x["id"])
            elif r["status"] == "unstable" and x["status"] == "survived":
                # the same rule as for any judge: a kill that does not repeat is "unstable", never "no test noticed"
                breaks[j] = {**r, "results": res, "tests_run": x["tests_run"] + r["tests_run"], "unstable_by_widening": True,
                             **({"narrow_tests_run": x.get("narrow_tests_run", x["tests_run"])}
                                if not x.get("found_by_widening") else {"found_by_widening": True})}
            else:
                breaks[j] = _unreliable_merge({**x, "results": res, "tests_run": x["tests_run"] + r["tests_run"]}, r)
        # lines first reached in this batch: break them now with this batch's judges
        for rel, sl in sorted(open_lines):
            js = judges_for(blines.get(rel, {}).get(sl, set()))
            if not js:
                continue
            open_lines.discard((rel, sl))
            m, fr = models[rel], files_report[rel]
            covered = cmap.covered_lines(rel)
            for key in ("unreached", "import_only", "only_set_aside_tests"):
                if sl in fr.get(key, []):
                    fr[key].remove(sl)
            w["lines_reached_by_wider"].append({"file": rel, "line": sl, "tests": len(js)})
            for ln in [x for x in changes[rel] if m.stmt_start(x) == sl]:
                if time.perf_counter() >= deadline:
                    fr["reached"].append(ln)
                    fr.setdefault("not_tried_budget", []).append(ln)
                    continue
                b, why = m.break_for_line(ln, covered)
                if b is None:     # filtered or nothing to break, not "reached"
                    if why.startswith("filtered:"):
                        r_ = why.split(":", 1)[1]
                        fr.setdefault("filtered", {})[ln] = r_
                        report["filtered_lines_by_rule"][r_] = report["filtered_lines_by_rule"].get(r_, 0) + 1
                    else:
                        fr.setdefault("nothing_to_break", []).append(ln)
                    continue
                fr["reached"].append(ln)
                w["new_breaks"] += 1
                tests_of[b.id] = (b, js)
                x = {**run_break(b, js), "found_by_widening": True}
                breaks.append(x)
                if x["status"] in ("survived", "unstable", UNRELIABLE):
                    open_surv.add(x["id"])     # later batches may still catch it
    w["batches"], w["test_files_mapped"], w["stopped"] = batches, mapped, stop_why
    for rel, ls in neg_before.items():
        fr = files_report[rel]
        for sl in ls:
            if sl in fr["reached"] or (rel, sl) in {(d["file"], d["line"]) for d in w["lines_reached_by_wider"]}:
                continue
            for key in ("unreached", "import_only", "only_set_aside_tests"):
                if sl in fr.get(key, []):
                    fr[key].remove(sl)
            if sl in aside_cov.get(rel, {}):
                key = "only_set_aside_tests"
            elif sl in cmap.import_only.get(rel, set()) or sl in wimport.get(rel, set()):
                key = "import_only"
            else:
                key = "unreached"
            fr.setdefault(key, []).append(sl)
    rejudge()
    w["survivors_after"] = sum(1 for x in breaks if x["status"] in ("survived", "unstable"))
    w["lines_no_test_after"] = sum(len(f["unreached"]) + len(f["import_only"]) + len(f.get("only_set_aside_tests", []))
                                   for f in files_report.values())
    if not w["complete"]:
        _unreached_budget(files_report)
        pct = _map_pct(len(narrow) + mapped, len(wide))
        label = "checked against the tests in %d of %d test files that import this code (%d%% of the map); the others " \
                "were not run before %s" % (len(narrow) + mapped, len(wide), pct, _wider_end(w))
        w["label"], w["map_percent"] = label, pct
        for x in breaks:
            if x["status"] in ("survived", "unstable"):
                x["checked_against"], x["map_percent"] = label, pct
    pg.note("widening: survivors %d -> %d, lines no test runs %d -> %d; %d of %d wider test files mapped (%s)"
            % (w["survivors_before"], w["survivors_after"], w["lines_no_test_before"], w["lines_no_test_after"],
               mapped, len(extra), stop_why))


def _unreached_budget(files_report):
    """When the budget ended the wider check, a line no test was found for is not
    "run by no test": the tests not yet checked might run it. It gets its own list."""
    for fr in files_report.values():
        if fr.get("unreached"):
            fr["unreached_budget"] = sorted(set(fr.get("unreached_budget", [])) | set(fr["unreached"]))
            fr["unreached"] = []


def n_(n, one, many=None):
    """'1 line', '2 lines' (never '1 lines')."""
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def _timed_out(clean, set_aside):
    """Tests the per-test timeout stopped: in the map run, or in a screening run."""
    return sorted({t for t, r in clean.items() if r.get("outcome") == "timed out"}
                  | {t for t, why in set_aside.items() if why.endswith(": timed out")})


def _credit_importers(lines, models, graph, clean, credit, also=None, deadline=None):
    """Where a test runs a line outside every function (in `lines`, or in
    `also`, the map already used for judging), every test in `clean` from a file whose import at
    collection runs that line (graph.top_importers) judges it too. Lines no test runs stay
    import-only and are not broken. Fills `credit` with what was added.

    Memory: a module imported by most test files has most tests as users, for each of its lines a test
    runs. The users are one frozenset per module, shared by its credited lines (in `credit`, and in `lines`
    where they hold every test the line already had); a line gets a set of its own only when it had tests
    from elsewhere. The map's line sets are never changed in place (they are replaced), so sharing is safe."""
    if graph is None:
        return
    for rel, m in models.items():
        budget.check(deadline, "crediting the lines that run at import")
        cand = set(lines.get(rel) or {}) | set((also or {}).get(rel) or {})
        users = None
        for ln in sorted(cand):
            node = m.stmt_at(ln)
            if node is None or _inside_function(m, node):
                continue
            if users is None:
                files = graph.top_importers(rel)
                users = frozenset(t for t in clean if t.split("::", 1)[0] in files)
            if not users:
                break
            per = lines.setdefault(rel, {})
            had = per.get(ln)
            per[ln] = users if had is None or had <= users else had | users
            cr = credit.setdefault(rel, {})
            cr[ln] = users if ln not in cr else cr[ln] | users


def _inside_function(m, node):
    p = m.parent.get(node)
    while p is not None:
        if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return True
        p = m.parent.get(p)
    return False


def _static_plan(models, changes, deadline=None):
    """None if some changed line could be broken. Otherwise, per file, why no line
    can be: filtered by a rule, nothing an operator applies to, or outside every function (it runs
    when the module is imported; dyetb breaks no such line). Decided without running anything."""
    plan = {}
    for rel, lines in changes.items():
        budget.check(deadline, "looking for a changed line that can be broken")
        m = models[rel]
        fr = {"executable": 0, "reached": [], "unreached": [], "import_only": [], "only_failing_tests": []}
        seen = set()
        for ln in lines:
            node = m.stmt_at(ln)
            if node is None or isinstance(node, DECLARATIONS):
                continue
            fr["executable"] += 1
            why = m.arid_reason(node)
            if why:
                fr.setdefault("filtered", {})[ln] = why
                continue
            if not _inside_function(m, node):
                if node.lineno not in seen:
                    seen.add(node.lineno)
                    fr["import_only"].append(node.lineno)
                continue
            b, why = m.break_for_line(ln, None)
            if b is not None:
                return None
            if why.startswith("filtered:"):
                fr.setdefault("filtered", {})[ln] = why.split(":", 1)[1]
            else:
                fr.setdefault("nothing_to_break", []).append(ln)
        plan[rel] = fr
    return plan


def _name_matcher(changes):
    """A test predicate: is the test file named after one of the changed modules? `orders/totals.py`
    matches test_totals.py, test_totals_api.py, totals_test.py; a package's __init__.py its folder name."""
    stems = set()
    for rel in changes:
        b = os.path.basename(rel)[:-3]
        stems.add(os.path.basename(os.path.dirname(rel)) if b == "__init__" else b)
    stems.discard("")
    rx = re.compile(r"(^|_)(%s)(_|$)" % "|".join(re.escape(x) for x in sorted(stems))) if stems else None

    def named(f):
        if rx is None:
            return False
        n = os.path.basename(f)[:-3] if f.endswith(".py") else os.path.basename(f)
        n = n[5:] if n.startswith("test_") else (n[:-5] if n.endswith("_test") else n)
        return bool(rx.search(n))
    return named


UNCOLLECTED = "not judged: a test file that imports this code failed to collect"
DEFERRED_STATUS = "not judged: a test file that imports this code was deferred and is not mapped yet"
MAP_SHARE = 0.4         # default --map-share: the share of a check's budget it may spend on the coverage map
CONFIG_EXCLUDED = ("not collected by the repo's pytest configuration (testpaths, python_files, norecursedirs "
                   "or collect_ignore)")
ROOTS_EXCLUDED = "under none of the test roots in the dyetb configuration (%s)"
DEFAULT_EXCLUDED = "not collected: pytest's default (norecursedirs) leaves out the folder %s/"
# pytest's own norecursedirs when the repo sets none (a repo's setting replaces this list)
PYTEST_DEFAULT_NORECURSE = ("*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}")


def _repo_sets_norecursedirs(root):
    """Whether the pytest configuration in folder `root` sets norecursedirs: True, False, or None when the
    folder holds no pytest configuration. pytest takes the first of pytest.ini, pyproject.toml (with a pytest
    table), tox.ini ([pytest]), setup.cfg ([tool:pytest])."""
    import configparser
    ini = os.path.join(root, "pytest.ini")
    if os.path.isfile(ini):
        cp = configparser.ConfigParser(interpolation=None)
        try:
            cp.read(ini)
        except configparser.Error:
            return True          # cannot tell: never blame pytest's defaults
        return cp.has_option("pytest", "norecursedirs")
    pp = os.path.join(root, "pyproject.toml")
    if os.path.isfile(pp):
        try:
            try:
                import tomllib
            except ImportError:      # Python 3.10
                tomllib = None
            if tomllib is not None:
                with open(pp, "rb") as fh:
                    tool = tomllib.load(fh).get("tool", {}).get("pytest")
                if isinstance(tool, dict):
                    opts = tool.get("ini_options", tool)
                    return "norecursedirs" in opts
            else:
                txt = open(pp, encoding="utf-8").read()
                if re.search(r"^\[tool\.pytest(\.ini_options)?\]", txt, re.M):
                    return bool(re.search(r"^\s*norecursedirs\s*=", txt, re.M))
        except (OSError, ValueError):
            return True
    return _repo_sets_norecursedirs_cfg(root)


def _repo_sets_norecursedirs_cfg(root):
    import configparser
    for name, sect in (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest")):
        f = os.path.join(root, name)
        if os.path.isfile(f):
            cp = configparser.ConfigParser(interpolation=None)
            try:
                cp.read(f)
            except configparser.Error:
                return True
            if cp.has_section(sect):
                return cp.has_option(sect, "norecursedirs")
    return None


def _default_norecurse_dir(f, root):
    """The folder of test file `f` that pytest's default norecursedirs leaves out, or None. The pytest
    configuration that counts is the nearest one above that folder (a subproject's own, in a monorepo);
    when it sets norecursedirs, its own setting decides and this returns None."""
    import fnmatch
    parts = f.split("/")[:-1]
    for i, d in enumerate(parts):
        if any(fnmatch.fnmatch(d, pat) for pat in PYTEST_DEFAULT_NORECURSE):
            for j in range(i, -1, -1):
                sets = _repo_sets_norecursedirs(os.path.join(root, *parts[:j]))
                if sets is not None:
                    return None if sets else "/".join(parts[:i + 1])
            return "/".join(parts[:i + 1])
    return None


def _attach_tasks(report, root, tasks_dir):
    """Agent mode: every finding gets its task (dyetb/tasks.py) in the JSON report, as text
    ("task") and as the diff of its break; with --tasks DIR the task files are written too."""
    from . import tasks as T
    shown_dir = T.DEFAULT_DIR
    if tasks_dir:
        a = os.path.abspath(tasks_dir)
        shown_dir = os.path.relpath(a, os.getcwd()).replace(os.sep, "/") if not os.path.relpath(a, os.getcwd()).startswith("..") else a
    path_arg = os.path.relpath(root, os.getcwd()).replace(os.sep, "/")
    path_arg = root if path_arg.startswith("..") else path_arg
    base = report.get("base")
    setup = None if tasks_dir else ("If `%s/<id>.json` is not there yet, write the task files first: `dyetb check%s%s --tasks %s`."
                                    % (shown_dir, "" if path_arg in ("", ".") else " " + path_arg,
                                       (" --base %s" % base if base else " --all")
                                       + (" --tests " + " ".join(report["test_files"]) if report.get("test_files") else ""), shown_dir))
    built = []
    for x in report["findings"]:
        try:
            t = T.build(x, root, shown_dir, path_arg, base)
        except (OSError, ValueError) as e:      # the working tree changed while dyetb ran
            x["task_error"] = str(e)
            continue
        x["diff"] = t["diff"]
        x["task"] = T.markdown(t, setup)
        x["verify"] = t["verify"]
        built.append(t)
    if tasks_dir:
        T.write(os.path.abspath(tasks_dir), built, marked=report.get("marked_hidden") or ())
        report["tasks"] = {"dir": os.path.abspath(tasks_dir), "written": len(built)}


def _why_uncollected(f, failed, cfg=None, root=None):
    """Why test file `f` was not collected: under none of the configured test roots; the collection
    error pytest gave for it (or for a folder or conftest.py over it); else the repo's pytest
    configuration left it out. Only "error" blocks judging."""
    if cfg is not None and cfg.roots is not None and cfg.root_of(f) is None:
        return {"kind": "roots", "reason": ROOTS_EXCLUDED % cfg.where}
    parts = f.split("/")
    for i in range(len(parts), -1, -1):
        k = "/".join(parts[:i]) or "."
        if k in failed:
            return {"kind": "error", "reason": failed[k]}
    d = _default_norecurse_dir(f, root) if root else None
    if d is not None:      # report text only: still kind "config" (left out on purpose, never an error)
        return {"kind": "config", "by": "pytest_default", "reason": DEFAULT_EXCLUDED % d}
    return {"kind": "config", "reason": CONFIG_EXCLUDED}


def _not_judged_uncollected(report, graph, changes, breaks, files_report):
    """A test file that imports changed code but failed to collect (a collection error) might notice a
    break there. So no line of a changed file such a test file imports is reported as "no test
    noticed" or "no test runs": its breaks that survived are not judged, and its lines no test ran
    are listed apart. A test file the repo's own pytest configuration leaves out on purpose is
    listed with its reason but does not block judging (the repo does not run it either)."""
    left = {x["file"]: x for x in report.get("selection_not_collected") or [] if x["kind"] == "error"}
    out = _not_judged_by(graph, changes, breaks, files_report, left, "not_judged_uncollected", UNCOLLECTED)
    if out is not None:
        out["test_files"] = [left[f] for f in sorted({t for ts in out["files"].values() for t in ts})]
        report["not_judged_uncollected"] = out


def _not_judged_deferred(report, graph, changes, breaks, files_report):
    """The same for test files a warm-up deferred (dyetb warm --defer) that no warm-up has mapped yet:
    the check did not run them, and they might notice a break in a changed file they import."""
    left = {f: {"file": f} for f in (report.get("deferred") or {}).get("files", []) if not report.get("warm")}
    out = _not_judged_by(graph, changes, breaks, files_report, left, "not_judged_deferred", DEFERRED_STATUS)
    if out is not None:
        out["test_files"] = sorted({t for ts in out["files"].values() for t in ts})
        report["not_judged_deferred"] = out


class _MapClock:
    """The mapping share of a check's budget (--map-share), counted as time spent mapping: the narrow map
    and every wider map draw on one allowance, so a long breaking phase does not use up the share."""

    def __init__(self, allowance, deadline):
        self.allowance, self.deadline, self.spent = allowance, deadline, 0.0

    def until(self):
        """The deadline for the next map: the end of the budget or of the share left, whichever is first."""
        return min(self.deadline, time.perf_counter() + max(0.0, self.allowance - self.spent))

    def run(self, fn, *a, **k):
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            self.spent += time.perf_counter() - t

    def stopped_by(self):
        """What ended an incomplete map: "share" while budget is left, else "budget"."""
        return "share" if time.perf_counter() < self.deadline - 1 else "budget"


def _wider_end(w):
    return "the mapping share of the budget ended (--map-share)" if w.get("stopped_by") == "share" else "the budget ended"


def _map_stopped_by_share(report):
    mi, w = report.get("map_incomplete") or {}, report.get("widening") or {}
    return mi.get("stopped_by") == "share" or w.get("stopped_by") == "share"


def _not_judged_map(report, graph, changes, breaks, files_report):
    """Test files the check did not map before its mapping share (--map-share) or its budget ended (the
    narrow map, then the wider one). In a changed file such a test file imports, a line no mapped test
    runs is "not judged: map incomplete" (not "run by no test"). A break mapped tests run and did not
    notice stays a finding, labelled "not certain" with the map percent and the number of unmapped test
    files that import its file."""
    mi = report.get("map_incomplete") or {}
    w = report.get("widening") or {}
    left = list(mi.get("files", []))
    left += [f for f in w.get("unmapped_files", []) if f not in set(left)]
    if graph is None or not left:
        return
    lset = set(left)
    per_file = {rel: sorted(graph.importers_of(rel) & lset) for rel in changes}
    per_file = {rel: v for rel, v in per_file.items() if v}
    out = {"files": per_file, "lines": 0, "unmapped_test_files": len(left)}
    for rel, fr in files_report.items():
        if rel not in per_file:
            continue
        nj = set(fr.get("not_judged_map", []))
        for k in ("unreached", "import_only", "unreached_budget"):
            nj |= set(fr.get(k, []))
            fr[k] = []
        if nj:
            fr["not_judged_map"] = sorted(nj)
            out["lines"] += len(nj)
    if out["lines"]:
        report["not_judged_map"] = out
    wide_n = (report.get("selection") or {}).get("wide_test_files") or 0
    if not wide_n:
        return
    mapped = max(0, wide_n - len(left))
    pct = _map_pct(mapped, wide_n)
    label = ("checked against the tests in %d of %d test files that import this code (%d%% of the map); the others "
             "were not run before %s" % (mapped, wide_n, pct, "the mapping share of the budget ended (--map-share)"
                                         if _map_stopped_by_share(report) else "the budget ended"))
    old = w.get("label")
    for x in breaks:
        if x["status"] not in ("survived", "unstable") or x["file"] not in per_file:
            continue
        n = len(per_file[x["file"]])
        mine = "%s; %s that import%s this code %s not mapped" % (
            label, n_(n, "test file"), "s" if n == 1 else "", "was" if n == 1 else "were")
        ca = x.get("checked_against") or ""
        if old and ca.startswith(old):
            ca = ca[len(old):].lstrip("; ")
        x["checked_against"] = mine + ("; " + ca if ca else "")
        x["map_percent"] = pct
        x["unmapped_test_files"] = n


def _not_certain_dynamic(report, graph, changes, breaks, cmap):
    """Imports by a name dyetb cannot read from the source (imports.ImportGraph.dynamic) that could load a
    changed file are named in the report (dynamic_imports). A break no test noticed in such a file is "not
    certain" when a test file that imports the module making the call (or is it) has no map in this check:
    it may load the code in a way the import graph does not show, and its tests were not run against it."""
    if graph is None or not getattr(graph, "dynamic", None):
        return
    mapped = {n.split("::", 1)[0] for n in cmap.clean}
    tests = {f for f in graph.files if gitdiff.is_test_path(f) and os.path.basename(f) != "conftest.py"}
    per_file = {}
    for rel in changes:
        hits = []
        for d in graph.dynamic_reaching(rel):
            reach = graph._with_conftest(graph._closure({d["file"]}), tests)
            hits.append({"file": d["file"], "line": d["line"], "prefix": d["prefix"],
                         "test_files": len(reach), "test_files_not_mapped": len(reach - mapped)})
        if hits:
            per_file[rel] = hits
    if not per_file:
        return
    report["dynamic_imports"] = {"files": per_file}
    for x in breaks:
        if x["status"] not in ("survived", "unstable") or x["file"] not in per_file:
            continue
        sites = [d for d in per_file[x["file"]] if d["test_files_not_mapped"]]
        if not sites:
            continue
        n = max(d["test_files_not_mapped"] for d in sites)
        mine = ("an import by a name dyetb cannot read from the source could load this code (%s), from %s not "
                "mapped in this check" % (", ".join("%s:%d" % (d["file"], d["line"]) for d in sites[:3]),
                                          n_(n, "test file")))
        ca = x.get("checked_against") or ""
        x["checked_against"] = (ca + "; " if ca else "") + mine
        x["dynamic_import"] = ["%s:%d" % (d["file"], d["line"]) for d in sites]


def _not_judged_by(graph, changes, breaks, files_report, left, key, status):
    """Lines of a changed file that a test file in `left` imports, which no other test noticed: survived
    breaks get `status`, and lines no test ran move to files_report[rel][key]."""
    out = {"files": {}, "lines": 0}
    if graph is None or not left:
        return None
    for rel in changes:
        hits = sorted(graph.importers_of(rel) & set(left))
        if hits:
            out["files"][rel] = hits
    for x in breaks:
        if x["file"] in out["files"] and x["status"] in ("survived", "unstable"):
            x["status_before_" + key.replace("not_judged_", "")] = x["status"]
            x["status"] = status
    for rel, fr in files_report.items():
        if rel not in out["files"]:
            continue
        nj = set(fr.get(key, []))
        for k in ("unreached", "import_only", "only_set_aside_tests", "unreached_budget"):
            nj |= set(fr.get(k, []))
            fr[k] = []
        for x in breaks:
            if x["file"] == rel and x["status"] == status:
                nj.add(x["line"])
                if x["line"] in fr["reached"]:
                    fr["reached"].remove(x["line"])
        fr[key] = sorted(nj)
        out["lines"] += len(nj)
    return out


def _categorize(files, models, changes):
    """Per changed line with code, one category, so the header's counts add up."""
    for rel, fr in files.items():
        m = models.get(rel)
        c = {"reached": 0, "filtered": 0, "nothing_to_break": 0, "unreached": 0, "import_only": 0,
             "only_set_aside_tests": 0, "only_failing_tests": 0, "unreached_budget": 0, "not_tried_budget": 0,
             "not_judged_unreliable": 0, "not_judged_uncollected": 0, "not_judged_deferred": 0, "not_judged_map": 0}
        unreliable = set(fr.get("not_judged_unreliable", []))
        uncollected = set(fr.get("not_judged_uncollected", []))
        deferred = set(fr.get("not_judged_deferred", []))
        unmapped = set(fr.get("not_judged_map", []))
        untried = set(fr.get("not_tried_budget", []))
        filt = {int(k) for k in fr.get("filtered", {})}
        nothing = set(fr.get("nothing_to_break", []))
        reached = set(fr.get("reached", []))
        for ln in changes.get(rel, []):
            node = m.stmt_at(ln) if m else None
            if node is None or isinstance(node, DECLARATIONS):
                continue
            sl = node.lineno
            if ln in filt:
                c["filtered"] += 1
            elif ln in nothing:
                c["nothing_to_break"] += 1
            elif sl in uncollected:
                c["not_judged_uncollected"] += 1
            elif sl in deferred:
                c["not_judged_deferred"] += 1
            elif sl in unmapped:
                c["not_judged_map"] += 1
            elif sl in fr.get("only_set_aside_tests", []):
                c["only_set_aside_tests"] += 1
            elif sl in fr.get("import_only", []):
                c["import_only"] += 1
            elif sl in fr.get("unreached", []):
                c["unreached"] += 1
            elif sl in fr.get("unreached_budget", []):
                c["unreached_budget"] += 1
            elif ln in untried:
                c["not_tried_budget"] += 1
            elif ln in unreliable:
                c["not_judged_unreliable"] += 1
            elif sl in fr.get("only_failing_tests", []):
                c["only_failing_tests"] += 1
            elif ln in reached:
                c["reached"] += 1
            else:
                c["reached"] += 1      # a line of a statement whose first line was broken
        fr["counts"] = c


_PURE_BAN = (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)


def _merge_nested(survivors, models):
    """When removing a loop or `if` and removing the one statement inside it both
    survive, they have the same effect (the header has no call, so evaluating it changes nothing):
    one finding is reported, the outer one, and the inner one points to it."""
    by_line = {(x["file"], x["line"]): x for x in survivors if x["operator"] == "SBR"}
    for x in sorted(survivors, key=lambda y: (y["file"], y["line"])):
        if x["operator"] != "SBR" or x.get("same_effect_as"):
            continue
        m = models.get(x["file"])
        node = m.stmt_at(x["line"]) if m else None
        while isinstance(node, (ast.For, ast.While, ast.If)) and len(node.body) == 1 and not node.orelse:
            head = node.iter if isinstance(node, ast.For) else node.test
            if any(isinstance(n, _PURE_BAN) for n in ast.walk(head)):
                break
            inner = node.body[0]
            y = by_line.get((x["file"], inner.lineno))
            if y is None or y is x or y["status"] != x["status"] or y.get("same_effect_as"):
                break
            y["same_effect_as"] = x["id"]
            x.setdefault("same_effect_lines", []).append(inner.lineno)
            node = inner


def _names(x, k=3):
    names = [t for t, o in (x.get("results") or {}).items() if o == "passed" and not t.startswith("<")]
    return names[:k], max(0, len(names) - k)


def _print_short(r, out):
    p = lambda *a: print(*a, file=out)
    files = r["files"]
    changed = sum(f["changed"] for f in files.values())
    execu = sum(f["executable"] for f in files.values())
    p("dyetb check: %s (%d with code) in %s (base: %s)" % (n_(changed, "changed line"), execu, n_(len(files), "file"), r["base_how"]))
    p("  No changed line can be broken, so no test was run (%.0f s)." % r["timing"]["total_s"])
    p("  " + _cache_line(r.get("cache_state") or {"state": "not needed"}))
    p("  No break was tried, so nothing was measured. This is not a pass (exit %d)." % r["exit"])
    nf = sum(r["filtered_lines_by_rule"].values())
    if nf:
        p("  %s skipped as not worth a test (filter rules)" % n_(nf, "line"))
    p("")
    lines = [(rel, f["import_only"]) for rel, f in files.items() if f["import_only"]]
    if lines:
        p("Changed lines outside every function (they run when the module is imported; not broken):")
        for rel, ls in lines:
            p("  %s: %s %s" % (rel, "line" if len(ls) == 1 else "lines", _ranges(ls)))
        p("")
    lines = [(rel, f["nothing_to_break"]) for rel, f in files.items() if f.get("nothing_to_break")]
    if lines:
        p("Changed lines with nothing dyetb can break (no operator applies; not broken):")
        for rel, ls in lines:
            p("  %s: %s %s" % (rel, "line" if len(ls) == 1 else "lines", _ranges(ls)))
        p("")
    p(FOOTER)


def _write_json(path, report):
    if path:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w") as fh:
            json.dump(report, fh, indent=1, sort_keys=True, default=str)


def _ranges(lines):
    out, start, prev = [], None, None
    for ln in sorted(lines):
        if start is None:
            start = prev = ln
        elif ln == prev + 1:
            prev = ln
        else:
            out.append((start, prev))
            start = prev = ln
    if start is not None:
        out.append((start, prev))
    return ", ".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in out)


def _why_nothing(cnt, b):
    """One plain sentence on why no break was tried."""
    if b.get("breaks_not_tried"):
        return "The budget ran out before the first break. Give more time with --budget."
    parts = []
    for key, what in (("unreached", "run by no test"), ("only_set_aside_tests", "run only by tests that were set aside"),
                      ("not_judged_unreliable", "run by tests, but a test that runs it was set aside as unreliable"),
                      ("not_judged_uncollected", "not judged: a test file that imports it failed to collect"),
                      ("not_judged_deferred", "not judged: a test file that imports it was deferred and is not mapped yet"),
                      ("not_judged_map", "not judged: map incomplete (a test file that imports it was not mapped in time)"),
                      ("import_only", "run only when the module is imported"),
                      ("only_failing_tests", "run only by tests that already fail"),
                      ("nothing_to_break", "run by tests but with nothing dyetb can break"),
                      ("filtered", "skipped by the filter rules")):
        if cnt.get(key):
            parts.append("%s %s" % (n_(cnt[key], "changed line is", "changed lines are"), what))
    return ("Every changed line with code is accounted for below: %s." % "; ".join(parts)) if parts else \
        "No changed line had a test that could judge a break."


def _print_report(r, out):
    files = r["files"]
    changed = sum(f["changed"] for f in files.values())
    cnt = {}
    for f in files.values():
        for k, v in (f.get("counts") or {}).items():
            cnt[k] = cnt.get(k, 0) + v
    b = r["budget"]
    caught = sum(1 for x in r["breaks"] if x["status"] == "caught")
    surv = sum(1 for x in r["breaks"] if x["status"] == "survived")
    unst = sum(1 for x in r["breaks"] if x["status"] == "unstable")
    p = lambda *a: print(*a, file=out)
    execu = sum(f["executable"] for f in files.values())
    lines_word = lambda ls: "line" if len(ls) == 1 else "lines"
    first = _cache_first_line(r)
    if first:
        p(first)
    p("dyetb check: %s (%d with code) in %s (base: %s)" % (n_(changed, "changed line"), execu, n_(len(files), "file"), r["base_how"]))
    p("  " + _cache_line(r.get("cache_state") or {"state": None}, (r.get("cache") or {}).get("reuse")))
    if _invalid_line(r):
        p("  " + _invalid_line(r))
    if r.get("setup"):
        p("  Setup %s" % r["setup"])
    if (r.get("fork_server") or {}).get("dropped"):
        p("  Fork server stopped during the check (%s); later runs started a new Python process each."
          % r["fork_server"]["dropped"])
    if r.get("outside_source"):
        p("  %s outside the configured source paths, not checked: %s"
          % (n_(len(r["outside_source"]), "changed file is", "changed files are"), ", ".join(r["outside_source"][:5])
             + (" and %d more" % (len(r["outside_source"]) - 5) if len(r["outside_source"]) > 5 else "")))
    p("  %s run by tests; %s run by no test" % (n_(cnt.get("reached", 0) + cnt.get("nothing_to_break", 0)
                                                 + cnt.get("not_tried_budget", 0) + cnt.get("not_judged_unreliable", 0),
                                                 "line is", "lines are"),
                                              n_(cnt.get("unreached", 0), "line is", "lines are")))
    if cnt.get("not_tried_budget"):
        p("  %s run by tests but not tried: the budget ran out first (listed below)"
          % n_(cnt["not_tried_budget"], "line is", "lines are"))
    nu = r.get("selection_not_collected") or []
    if nu:
        kinds = {}
        for x in nu:
            k = "default" if x.get("by") == "pytest_default" else x["kind"]
            kinds[k] = kinds.get(k, 0) + 1
        p("  %s that import%s the changed code %s not collected (%s; listed below)"
          % (n_(len(nu), "test file"), "s" if len(nu) == 1 else "", "was" if len(nu) == 1 else "were",
             "; ".join(w for w in ("%d with a collection error" % kinds["error"] if kinds.get("error") else "",
                                   "%d left out by the repo's pytest configuration" % kinds["config"] if kinds.get("config") else "",
                                   "%d left out by pytest's default (norecursedirs)" % kinds["default"] if kinds.get("default") else "",
                                   "%d under none of the configured test roots" % kinds["roots"] if kinds.get("roots") else "")
                       if w)))
    if cnt.get("not_judged_uncollected"):
        p("  %s not judged: a test file that imports %s failed to collect (listed below)"
          % (n_(cnt["not_judged_uncollected"], "line is", "lines are"), "it" if cnt["not_judged_uncollected"] == 1 else "them"))
    if cnt.get("not_judged_deferred"):
        p("  %s not judged: a test file that imports %s was deferred and is not mapped yet (listed below)"
          % (n_(cnt["not_judged_deferred"], "line is", "lines are"), "it" if cnt["not_judged_deferred"] == 1 else "them"))
    if cnt.get("not_judged_map"):
        p("  %s not judged: map incomplete, a test file that imports %s was not mapped in time (listed below)"
          % (n_(cnt["not_judged_map"], "line is", "lines are"), "it" if cnt["not_judged_map"] == 1 else "them"))
    dyn = (r.get("dynamic_imports") or {}).get("files") or {}
    if dyn:
        sites = sorted({(d["file"], d["line"], d["prefix"]) for v in dyn.values() for d in v})
        p("  Imports by a name dyetb cannot read from the source could load %s: %s. A finding there is not certain "
          "while a test file that makes such an import is not mapped." % (
              n_(len(dyn), "changed file"), ", ".join("%s:%d (%s)" % (f, ln, "any module" if not pre else "modules "
                                                                       "under %s" % pre.rstrip(".")) for f, ln, pre in sites[:5])
              + (" and %d more" % (len(sites) - 5) if len(sites) > 5 else "")))
    if cnt.get("not_judged_unreliable"):
        p("  %s run by tests but not judged: a test that runs %s is unreliable (listed below)"
          % (n_(cnt["not_judged_unreliable"], "line is", "lines are"), "it" if cnt["not_judged_unreliable"] == 1 else "them"))
    if cnt.get("unreached_budget"):
        p("  %s not reached by the tests checked, and the budget ran out before the rest were checked (listed below)"
          % n_(cnt["unreached_budget"], "line was", "lines were"))
    if cnt.get("import_only"):
        p("  %s only when the module is imported, never inside a test" % n_(cnt["import_only"], "line runs", "lines run"))
    if cnt.get("only_set_aside_tests"):
        p("  %s only by tests that were set aside" % n_(cnt["only_set_aside_tests"], "line is run", "lines are run"))
    if cnt.get("only_failing_tests"):
        p("  %s only by tests that already fail" % n_(cnt["only_failing_tests"], "line is run", "lines are run"))
    if cnt.get("nothing_to_break"):
        p("  %s run by tests but dyetb has nothing to break in %s (listed below)"
          % (n_(cnt["nothing_to_break"], "line is", "lines are"), "it" if cnt["nothing_to_break"] == 1 else "them"))
    p("  %s skipped as not worth a test (filter rules)" % n_(cnt.get("filtered", 0), "line"))
    hidden = len(r["cap"]["over_cap_not_shown"]) + len(r.get("marked_hidden") or [])
    ix = r.get("index") or {}
    if ix.get("mode", "none") != "none":
        p("  Index: %s; %d of the breaks were detected by the few tests it suggested, before the coverage map." % (
            "current for this tree" if ix["mode"] == "current" else "partial or of another state of the code (%s), used only to try likely tests first"
            % "; ".join(ix["why"][:2]), (ix.get("early") or {}).get("detected", 0)))
    elif ix.get("why") and not ix["why"][0].startswith("no index at .dyetb"):
        p("  Index: not used (%s)." % ix["why"][0])
    p("  %d of %s tried in %.0f s of a %.0f s budget: tests noticed %d, no test noticed %d%s%s"
      % (b["breaks_tried"], n_(b["breaks_possible"], "break"), b["used_s"], b["budget_s"], caught, surv,
         ", only in some runs %d" % unst if unst else "",
         " (%d findings shown, %d not shown; see below)" % (len(r["findings"]), hidden) if hidden else ""))
    fc = r.get("findings_count") or {}
    if fc.get("not_certain"):
        p("  Findings: %d certain, %d not certain (checked against part of the tests; each says why)"
          % (fc.get("certain", 0), fc["not_certain"]))
    if b["breaks_not_tried"]:
        p("  The budget ran out: %s not tried." % n_(b["breaks_not_tried"], "break was", "breaks were"))
    t = r.get("timing", {})
    c = r.get("cache", {})
    xc = r.get("cross_commit") or {}
    how = "cache used" if c.get("warm") else ("no cache" if not c.get("hits") and not xc.get("map_hits") and not xc.get("screen_hits")
                                             else "partly cached")
    if xc.get("map_hits") is not None:
        how += "; %d of %d test files mapped earlier" % (xc.get("map_hits", 0), xc.get("map_hits", 0) + xc.get("map_misses", 0))
    p("  Time: setup %.0f s (%s), breaking %.0f s, wider check %.0f s"
      % (t.get("setup_s", 0), how, t.get("breaking_s", 0), t.get("widening_s", 0)))
    w = r.get("widening") or {}
    sel = r.get("selection") or {}
    if sel.get("narrow_test_files") is not None:
        p("  Tests chosen: %s the changed code directly (%d directly or through other modules)"
          % (n_(sel["narrow_test_files"], "test file imports", "test files import"), sel["wide_test_files"]))
    if w.get("extra_test_files") is not None:
        p("  Wider check of every \"no test noticed\" and \"no test runs\": survivors %d -> %d, lines no test runs %d -> %d"
          % (w["survivors_before"], w["survivors_after"], w["lines_no_test_before"], w["lines_no_test_after"]))
        if not w.get("complete"):
            p("  The %s ended during the wider check: what follows was %s." % (
                "mapping share of the budget (--map-share)" if w.get("stopped_by") == "share" else "budget",
                w.get("label", "not fully checked")))
    p("")
    if r["findings"]:
        p("No test noticed these changes:")
        for x in r["findings"]:
            p("  %s:%d  in %s()%s" % (x["file"], x["line"], x["func"],
                                      "   [tests notice this only in some runs]" if x["status"] == "unstable" else ""))
            p("      %s" % x["description"])
            if x.get("same_effect_lines"):
                ls = x["same_effect_lines"]
                p("      Removing %s %s inside it has the same effect; it is not listed separately."
                  % (lines_word(ls), ", ".join(map(str, ls))))
            names, more = _names(x)
            if x["status"] == "unstable":
                p("      A test failed once with this change, then passed with it: no test notices it reliably.")
                if names:
                    p("      Tests that run this line and passed with the change:")
            else:
                p("      %s this line, and %s:" % ("1 test runs" if x["tests_run"] == 1 else "%d tests run" % x["tests_run"],
                                               "it still passed" if x["tests_run"] == 1 else "all still passed"))
            for n in names:
                p("        %s" % n)
            if more:
                p("        and %d more" % more)
            if x.get("checked_against"):
                p("      Not certain: %s." % x["checked_against"])
            elif x.get("complete"):
                p("      Every test the recorded dependencies cannot rule out (%d) was run against it." % x["cannot_rule_out"])
            p("      id %s   (if this is not worth a test: dyetb mark %s not-useful)" % (x["id"], x["id"]))
        if any(not x.get("complete") for x in r["findings"]):
            p("  \"No test noticed\" is about the tests that were run against the change, as listed; it is no proof that no")
            p("  existing test would notice it.")
        if r["cap"]["over_cap_not_shown"]:      # say how many the cap hid
            p("  ... and %s not shown: the display shows at most %d (%s); every finding is in the JSON report (--json)."
              % (n_(len(r["cap"]["over_cap_not_shown"]), "more finding"), r["cap"]["value"], r["cap"]["rule"]))
        if r.get("marked_hidden"):
            p("  %s not shown because %s marked not useful (dyetb mark)."
              % (n_(len(r["marked_hidden"]), "finding is", "findings are"), "it was" if len(r["marked_hidden"]) == 1 else "they were"))
        p("")
    elif not any(x["status"] in JUDGED for x in r["breaks"]):
        p("No break was %s, so nothing was measured. This is not a pass (exit %d)."
          % ("judged" if r.get("not_judged_unreliable") else "tried", r["exit"]))
        p("  %s" % _why_nothing(cnt, b))
        p("")
    elif r.get("not_judged_unreliable"):
        p("No break was shown to go unnoticed, but %s not judged because a test that runs the line is unreliable"
          " (listed below). This is not a pass (exit %d).\n" % (n_(len(r["not_judged_unreliable"]), "break was", "breaks were"), r["exit"]))
    elif cnt.get("not_judged_uncollected"):
        p("No break was shown to go unnoticed, but %s not judged because a test file that imports the code failed"
          " to collect (listed below). This is not a pass (exit %d).\n" % (n_(cnt["not_judged_uncollected"], "line was", "lines were"), r["exit"]))
    elif cnt.get("not_judged_deferred"):
        p("No break was shown to go unnoticed, but %s not judged because a test file that imports the code was"
          " deferred from the warm-up and is not mapped yet (listed below). This is not a pass (exit %d).\n"
          % (n_(cnt["not_judged_deferred"], "line was", "lines were"), r["exit"]))
    elif cnt.get("not_judged_map"):
        p("No break was shown to go unnoticed, but %s not judged because the coverage map was not complete: a test"
          " file that imports the code was not mapped in time (listed below). This is not a pass (exit %d).\n"
          % (n_(cnt["not_judged_map"], "line was", "lines were"), r["exit"]))
    else:
        p("Every break tried was noticed by at least one test.\n")
    nju = r.get("not_judged_uncollected") or {}
    if nu:
        p("Test files that import the changed code but were not collected (dyetb could not run them):")
        for x in nu:
            p("  %s" % x["file"])
            p("      %s" % x["reason"])
        if any(x["kind"] == "error" for x in nu):
            p("  Each subproject is collected in a pytest process of its own; run pytest in the subproject to see")
            p("  a collection error in full.")
        p("")
    if any(x["kind"] == "config" for x in nu):
        p("Files the repo's pytest configuration leaves out are listed only; the repo does not run them either,")
        p("so they do not stop dyetb from judging the lines they import.")
        p("")
    if any(x["kind"] == "roots" for x in nu):
        p("Files under none of the configured test roots are listed only; the configuration leaves them out,")
        p("so they do not stop dyetb from judging the lines they import.")
        p("")
    if nju.get("lines"):
        p("Not judged: a test file that imports this code failed to collect, so it might notice a break here")
        p("(these lines are not reported as \"no test noticed\" or \"no test runs\"):")
        for rel in sorted(nju["files"]):
            ls = r["files"].get(rel, {}).get("not_judged_uncollected", [])
            if ls:
                p("  %s: %s %s" % (rel, lines_word(ls), _ranges(ls)))
                p("      not collected: %s" % ", ".join(nju["files"][rel][:3]) + (" and %d more" % (len(nju["files"][rel]) - 3)
                                                                                if len(nju["files"][rel]) > 3 else ""))
        p("")
    njd = r.get("not_judged_deferred") or {}
    if njd.get("lines"):
        p("Not judged: a test file that imports this code was deferred from the warm-up (dyetb warm --defer) and is")
        p("not mapped yet, so it was not run and might notice a break here (these lines are not reported as")
        p("\"no test noticed\" or \"no test runs\"; a warm-up that maps the deferred files ends this):")
        for rel in sorted(njd["files"]):
            ls = r["files"].get(rel, {}).get("not_judged_deferred", [])
            if ls:
                p("  %s: %s %s" % (rel, lines_word(ls), _ranges(ls)))
                p("      deferred: %s" % ", ".join(njd["files"][rel][:3]) + (" and %d more" % (len(njd["files"][rel]) - 3)
                                                                         if len(njd["files"][rel]) > 3 else ""))
        p("")
    njm = r.get("not_judged_map") or {}
    if njm.get("lines"):
        mi = r.get("map_incomplete") or {}
        nf = njm.get("unmapped_test_files", 0)
        p("Not judged: map incomplete. %s not mapped before %s, so not run, and might" % (
            n_(nf, "test file was", "test files were"), "the mapping share of the budget ended (%d%%, --map-share)"
            % round(100 * (r.get("map_share") or mi.get("map_share") or 0)) if _map_stopped_by_share(r) else "the budget ended"))
        p("notice a break here (these lines are not reported as \"no test noticed\" or \"no test runs\"; a warm-up,")
        p("or a larger --budget or --map-share, ends this):")
        for rel in sorted(njm["files"]):
            ls = r["files"].get(rel, {}).get("not_judged_map", [])
            if ls:
                p("  %s: %s %s" % (rel, lines_word(ls), _ranges(ls)))
                p("      not mapped: %s" % ", ".join(njm["files"][rel][:3]) + (" and %d more" % (len(njm["files"][rel]) - 3)
                                                                             if len(njm["files"][rel]) > 3 else ""))
        p("")
    if r.get("not_judged_unreliable"):
        p("Not judged: a test that runs this line is unreliable (it caught the break, then failed on unchanged code,")
        p("so it was set aside; no other test caught the break. This is not \"no test noticed\"):")
        for x in sorted(r["not_judged_unreliable"], key=lambda y: (y["file"], y["line"])):
            p("  %s:%d  in %s()" % (x["file"], x["line"], x["func"]))
            p("      %s" % x["description"])
            ts = x.get("unreliable_tests") or []
            p("      unreliable: %s%s" % (", ".join(ts[:3]), " and %d more" % (len(ts) - 3) if len(ts) > 3 else ""))
            if x.get("aside_cap"):
                p("      judging stopped after %d tests were set aside for this break" % x["aside_cap"])
        p("")
    sections = [
        ("unreached", "Changed lines no test runs (not broken; a test that runs them would be the first step):"),
        ("not_tried_budget", "Changed lines run by tests but not tried, because the budget ran out first (no verdict; give more time with --budget):"),
        ("unreached_budget", "Changed lines not reached by the tests checked before the budget ran out (no verdict: tests not yet checked may run them):"),
        ("only_set_aside_tests", "Changed lines run only by tests that were set aside (in effect untested; not broken):"),
        ("import_only", "Changed lines that run only when the module is imported, never inside a test (not broken):"),
        ("nothing_to_break", "Changed lines run by tests with nothing dyetb can break (for example `return x`, or the text of a message; not broken):"),
    ]
    for key, title in sections:
        lines = [(rel, sorted(f[key])) for rel, f in files.items() if f.get(key)]
        if lines:
            p(title)
            for rel, ls in lines:
                p("  %s: %s %s" % (rel, lines_word(ls), _ranges(ls)))
            p("")
    if r.get("timed_out"):
        p("Tests stopped by the per-test timeout (%g s; --test-timeout), set aside as \"timed out\":" % r.get("test_timeout_s", 0))
        for t in r["timed_out"]:
            p("  %s" % t)
        p("")
    if r.get("set_aside"):
        p("Tests set aside because they failed on unchanged code (they judge no break):")
        for t in sorted(r["set_aside"]):
            p("  %s" % t)
        p("")
    failing = [(rel, f["only_failing_tests"]) for rel, f in files.items() if f["only_failing_tests"]]
    if failing:
        p("Changed lines run only by tests that already fail (not broken):")
        for rel, ls in failing:
            p("  %s: %s %s" % (rel, lines_word(ls), _ranges(ls)))
        p("")
    p(FOOTER)
