"""Warm-up status: what `dyetb warm` finished, what remains, and `dyetb cache-status`.

Each warm-up writes <cache>/warm/<state>.json at its end, finished or cut short by the budget. The
state is the per-commit cache key (mapping.state_key): dyetb version, Python, installed packages
and the content of every .py and pytest configuration file, so "the current commit" means this
exact working tree. cache-status counts again what is in the cache for that state: map entries are
checked file by file (xcache.py), screening test by test, so the counts stay true after a later
check has added to the cache.
"""
import json
import os
import sys
import time

from . import gitdiff
from .mapping import state_key
from .xcache import XCache

STATUS_DIR = "warm"


def stored_maps(xc, files):
    """The test files with a valid map entry in the cache: the one count of "mapped" that dyetb warm
    and dyetb cache-status both report."""
    return [f for f in files if xc.get_map(f) is not None]


def status_path(cache_base, key):
    return os.path.join(cache_base, STATUS_DIR, key + ".json")


def write_status(cache_base, key, root, status):
    if not cache_base:
        return
    p = status_path(cache_base, key)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    commit = gitdiff._git(root, "rev-parse", "HEAD", check=False) if gitdiff.is_repo(root) else None
    st = {**status, "state": key, "commit": commit, "updated": time.time()}
    with open(p + ".tmp", "w") as fh:
        json.dump(st, fh)
    os.replace(p + ".tmp", p)


def _pct(a, b):
    return 100 if not b else int(100 * a / b)


def _dur(s):
    s = max(0, int(round(s)))
    if s < 90:
        return "%d s" % s
    if s < 5400:
        return "%d min" % round(s / 60)
    return "%.1f h" % (s / 3600)


def describe_cut(st):
    """Lines for a warm-up the budget ended: what was finished, what remains, an estimate."""
    m, sc = st["map"], st["screening"]
    fin, rem = [], []
    if m.get("test_files") is None:
        fin.append("collecting the tests did not finish")
        rem.append("collecting the tests, the coverage map and flaky screening")
    else:
        fin.append("coverage map %d of %d test files (%d%%)" % (m["mapped"], m["test_files"], _pct(m["mapped"], m["test_files"])))
        if m["mapped"] < m["test_files"]:
            rem.append("coverage map: %d test files" % (m["test_files"] - m["mapped"]))
        if sc.get("tests") is None:
            fin.append("flaky screening not started")
            rem.append("flaky screening (%d runs of every test that runs the code)" % sc["runs"])
        else:
            done = sc["from_earlier_commits"] + (sc["to_screen"] if sc["runs_done"] >= sc["runs"] else 0)
            fin.append("flaky screening %d of %d tests (%d%%), %d of %d runs done for the %d still to screen"
                       % (done, sc["tests"], _pct(done, sc["tests"]), sc["runs_done"], sc["runs"], sc["to_screen"]))
            rem.append("flaky screening: %d of %d runs of %d tests" % (sc["runs"] - sc["runs_done"], sc["runs"], sc["to_screen"]))
    lines = ["  Finished: " + "; ".join(fin) + ".", "  Remaining: " + "; ".join(rem) + "."]
    est = st.get("estimate_s")
    if est is None:
        lines.append("  Estimate of the time still needed: none yet (%s)." % st.get("estimate_basis", "nothing finished in this run to measure"))
    else:
        lines.append("  Estimate of the time still needed: about %s (an estimate, from %s)." % (_dur(est), st["estimate_basis"]))
    return lines


def estimate(st, map_wall, files_done_here, screen_run_s):
    """(seconds or None, basis). map_wall: time this run spent mapping; files_done_here: test files it
    finished; screen_run_s: one screening run's time, measured or None."""
    m, sc = st["map"], st["screening"]
    if m.get("test_files") is None:
        return None, "collecting the tests did not finish, so the number of test files is not known"
    rate = map_wall / files_done_here if files_done_here else None
    left_files = m["test_files"] - m["mapped"]
    if left_files and rate is None:
        return None, "no test file finished mapping in this run, so there is no speed to go by"
    total, basis = 0.0, []
    if left_files:
        total += left_files * rate
        basis.append("%.1f s per test file mapped in this run" % rate)
    runs_left = sc["runs"] - (sc.get("runs_done") or 0)
    if sc.get("tests") is None or sc.get("to_screen"):
        per_run = screen_run_s
        if per_run is None:
            if rate is None:
                return None, "no screening run and no mapping finished in this run, so there is no speed to go by"
            per_run = m["test_files"] * rate       # a screening run runs about the tests the map ran
            basis.append("one screening run taken as long as mapping every test file")
        else:
            basis.append("%.0f s per screening run" % per_run)
        total += runs_left * per_run
    return total, ", ".join(basis)


# ---- dyetb cache-status ---------------------------------------------------------------------------

def add_parser(sub):
    p = sub.add_parser("cache-status", help="how complete the warm cache is for the current commit, and its age")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--cache-dir", help="the cache folder (default: .dyetb/cache)")
    p.add_argument("--json", dest="json_path")
    p.set_defaults(handler=lambda a: run_cache_status(a.path, a.cache_dir, a.json_path))


def _ago(t):
    return _dur(time.time() - t) + " ago"


def run_cache_status(root, cache_dir=None, json_path=None, out=None):
    """Exit 0: the warm-up for the current state is complete. 3: partial or none."""
    out = out or sys.stdout
    root = os.path.abspath(root)
    base = cache_dir or os.path.join(root, ".dyetb", "cache")
    key = state_key(root)
    commit = gitdiff._git(root, "rev-parse", "--short", "HEAD", check=False) if gitdiff.is_repo(root) else None
    dirty = bool(gitdiff._git(root, "status", "--porcelain", "--untracked-files=no", check=False)) if commit else False
    where = "commit %s%s" % (commit, ", with uncommitted changes" if dirty else "") if commit else "not a git repository"
    res = {"root": root, "cache_dir": base, "state": key, "commit": commit, "uncommitted_changes": dirty}
    print("dyetb cache-status: %s (%s)" % (root, where), file=out)
    st = None
    try:
        with open(status_path(base, key)) as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        pass
    if st is None:
        others = []
        try:
            for f in os.listdir(os.path.join(base, STATUS_DIR)):
                with open(os.path.join(base, STATUS_DIR, f)) as fh:
                    others.append(json.load(fh))
        except (OSError, ValueError):
            pass
        res.update({"warm_up": None, "complete": False})
        print("  No warm-up in the cache for the current state (this commit and working tree).", file=out)
        if others:
            last = max(others, key=lambda o: o.get("updated", 0))
            res["latest_other"] = {k: last.get(k) for k in ("commit", "updated", "complete")}
            print("  The latest warm-up in %s was for commit %s, %s%s. A check reuses what it can of it: entries for"
                  " unchanged files." % (base, (last.get("commit") or "?")[:7], _ago(last.get("updated", 0)),
                                         "" if last.get("complete") else " (unfinished)"), file=out)
        print("  Run `dyetb warm` to fill it.", file=out)
        _write(json_path, res)
        return 3
    xc = XCache(base, root)
    files = st.get("test_files") or []
    mapped = len(stored_maps(xc, files))
    judges = st.get("judges")
    aside = set(st.get("set_aside") or [])
    if judges is None:
        screened, n_j = None, None
    else:
        screened = sum(1 for t in judges if t in aside or xc.screened_ok(t))
        n_j = len(judges)
    complete = bool(files) and mapped == len(files) and judges is not None and screened == n_j
    if st.get("complete") and not files:     # a repo with no test file that reaches the code
        complete = True
    res.update({"warm_up": {"updated": st["updated"], "complete_when_written": st.get("complete")},
                "map": {"test_files": len(files) if st.get("test_files") is not None else None, "mapped": mapped},
                "screening": {"tests": n_j, "screened": screened,
                              "runs_done": (st.get("screening") or {}).get("runs_done"),
                              "runs": (st.get("screening") or {}).get("runs")},
                "complete": complete, "age_s": round(time.time() - st["updated"])})
    if st.get("test_files") is None:
        print("  Coverage map:     not started (the warm-up stopped while collecting the tests)", file=out)
    else:
        print("  Coverage map:     %d of %d test files (%d%%)" % (mapped, len(files), _pct(mapped, len(files))), file=out)
    if judges is None:
        print("  Flaky screening:  not started", file=out)
    else:
        sc = st.get("screening") or {}
        extra = ""
        if screened < n_j and sc.get("runs_done"):
            extra = "; %d of %d screening runs done for the rest" % (sc["runs_done"], sc["runs"])
        print("  Flaky screening:  %d of %d tests (%d%%)%s" % (screened, n_j, _pct(screened, n_j), extra), file=out)
    no_entry = st.get("no_entry") or {}
    left = [f for f in files if f in no_entry and xc.get_map(f) is None]
    if left:
        res["no_entry"] = {f: no_entry[f] for f in left}
        print("  Not mapped:       %d test files ran in the warm-up's map but have no entry: %s" % (
            len(left), "; ".join("%s (%s)" % (f, no_entry[f]) for f in left[:5]) + (" and %d more" % (len(left) - 5)
                                                                                    if len(left) > 5 else "")), file=out)
    print("  Age:              last written by dyetb warm %s (%s)"
          % (_ago(st["updated"]), time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(st["updated"]))), file=out)
    print("  Complete:         %s" % ("yes" if complete else "no: run `dyetb warm` again to continue from here"), file=out)
    _write(json_path, res)
    return 0 if complete else 3


def _write(path, data):
    if path:
        with open(path, "w") as fh:
            json.dump(data, fh, indent=1)
