"""Warm-up time estimates (dyetb warm), always labelled as estimates.

After collection, before any test has run, only counts are known: test files, tests per file, and
how long collecting every test took (each pytest run of the map imports its test files again, so
collection time stands in for the start-up cost). Test times are not known, so the cold estimate
is a range over two assumed test times. Where the cache holds a measurement of a test file from an
earlier warm-up (its tests' durations), that is used instead and said so.

Once the first batches of the map have finished, a measured estimate follows: the mean time per
test and the start-up per batch measured in this run, projected over what is left. Screening runs
every screened test SCREEN_RUNS times, one process at a time, so it is estimated from the same
per-test time.
"""
import fnmatch
import json
import os
import threading
import time

ASSUMED = (0.1, 1.0)      # seconds per test for the range before anything is measured
SCREEN_RUNS = 3


def human(s):
    if s is None:
        return "unknown"
    if s < 10:
        return "%.1f s" % s
    s = int(round(s))
    if s < 90:
        return "%d s" % s
    if s < 5400:
        return "%d min" % round(s / 60)
    return "%.1f h" % (s / 3600)


def file_counts(collected, files):
    want = set(files)
    out = {f: 0 for f in files}
    for nid in collected:
        f = nid.split("::", 1)[0]
        if f in want:
            out[f] += 1
    return out


def known_times(xc, files):
    """{test file: seconds its tests took} measured on an earlier warm-up (its cache entry), for files that
    have one. Start-up is left out: it is counted per pytest run of the map."""
    out = {}
    if xc is None or not getattr(xc, "on", False):
        return out
    for f in files:
        e = xc.get_map(f)
        if e is not None:
            out[f] = sum(t.get("duration", 0.0) for t in e.get("clean", {}).values())
    return out


def cold(counts, collect_s, jobs, n_batches, known):
    """The estimate printed after collection: (lines, dict for the report)."""
    tests = sum(counts.values())
    files = len(counts)
    startup = n_batches * (2.0 + (collect_s or 0.0) / max(1, n_batches))    # each run: interpreter + its share of collection
    lanes = max(1, min(jobs, n_batches))
    out = {"test_files": files, "tests": tests, "jobs": jobs, "batches": n_batches, "collect_s": collect_s,
           "basis": "counts only; assumed %.1f to %.1f s per test" % ASSUMED, "range_s": None, "known_files": len(known)}
    lines = ["warm-up estimate (an estimate, before any test has run): %d test files, %d tests, %d pytest runs of the "
             "map on %d worker%s" % (files, tests, n_batches, lanes, "" if lanes == 1 else "s")]
    rng = []
    for per in ASSUMED:
        unknown = sum(n for f, n in counts.items() if f not in known)
        test_s = unknown * per + sum(known.values())
        rng.append((test_s + startup) / lanes + SCREEN_RUNS * (test_s + (collect_s or 0.0)))
    out["range_s"] = [round(r) for r in rng]
    lines.append("  if a test takes %.1f s: about %s; if it takes %.1f s: about %s (mapping, then %d screening runs of "
                 "every test, one process at a time)" % (ASSUMED[0], human(rng[0]), ASSUMED[1], human(rng[1]), SCREEN_RUNS))
    per_known = None
    if known:
        n_known = sum(counts[f] for f in known)
        per_known = sum(known.values()) / n_known if n_known else None
        lines.append("  %d of the %d test files have a measured time from an earlier warm-up; those are used"
                     % (len(known), files))
    if per_known:
        test_s = sum(known.get(f, counts[f] * per_known) for f in counts)
        guess = (test_s + startup) / lanes + SCREEN_RUNS * (test_s + (collect_s or 0.0))
        out["from_measured_s"] = round(guess)
        lines.append("  from the times measured before (%.2f s per test): about %s" % (per_known, human(guess)))
    lines.append("  a measured estimate follows once the first batches are mapped")

    def secs(f):
        return known.get(f, counts[f] * per_known) if per_known else counts[f]
    slow = sorted(counts, key=lambda f: (-secs(f), f))[:5]
    if slow:
        if per_known:
            lines.append("  expected slowest (measured, else tests x the measured time per test): %s" % ", ".join(
                "%s (%s%s)" % (f, "" if f in known else "about ", human(secs(f))) for f in slow))
        else:
            lines.append("  expected slowest (most tests): %s" % ", ".join("%s (%d tests)" % (f, counts[f]) for f in slow))
    out["expected_slowest"] = slow
    return lines, out


class Measured:
    """Measured estimate during the map: fed each finished batch, prints once enough is known."""

    def __init__(self, progress, counts, collect_s, n_batches, lanes, screen_tests=None):
        self.pg, self.counts, self.collect_s, self.n_batches, self.lanes = progress, counts, collect_s or 0.0, n_batches, max(1, lanes)
        self.screen_tests = screen_tests if screen_tests is not None else sum(counts.values())
        self.done_batches, self.test_s, self.tests, self.startup_s = 0, 0.0, 0, 0.0
        self.printed = None
        self.files = {}          # test file -> seconds its tests took, measured in this run
        self.lock = threading.Lock()

    def batch(self, files, tests, startup_s, label=None):
        """files: the batch's test files; tests: {nodeid: {"duration"}}; startup_s: run wall minus test time.
        Prints the batch's time and its slowest files (label: e.g. "batch 3 of 40")."""
        per = {f: 0.0 for f in files}
        for nid, t in tests.items():
            f = nid.split("::", 1)[0]
            if f in per:
                per[f] += t.get("duration", 0.0)
        with self.lock:
            self.files.update(per)
            if self.pg is not None and self.pg.detail and label:
                top = sorted(per, key=lambda f: (-per[f], f))[:3]
                self.pg.note("coverage map: %s mapped in %s (%s start-up): slowest %s" % (
                    label, human(sum(per.values()) + startup_s), human(startup_s),
                    ", ".join("%s %s" % (f, human(per[f])) for f in top)))
            self.done_batches += 1
            self.test_s += sum(t.get("duration", 0.0) for t in tests.values())
            self.tests += len(tests)
            self.startup_s += startup_s
            if self.printed is None and self.tests and self.done_batches >= min(self.lanes, self.n_batches):
                self.printed = self._estimate()
                if self.pg is not None and self.pg.detail:
                    self.pg.note(self.printed["text"])

    def _estimate(self):
        per = self.test_s / self.tests
        start = self.startup_s / self.done_batches
        total_tests = sum(self.counts.values())
        map_s = (total_tests * per + self.n_batches * start) / self.lanes
        screen_s = SCREEN_RUNS * (self.screen_tests * per + self.collect_s)
        return {"per_test_s": round(per, 4), "startup_per_batch_s": round(start, 2), "map_s": round(map_s),
                "screen_s": round(screen_s), "total_s": round(map_s + screen_s), "batches_measured": self.done_batches,
                "text": "warm-up estimate (an estimate, measured on the first %s: %.2f s per test, %.1f s start-up "
                        "per run): a cold warm-up takes about %s (mapping %s on %d worker%s, screening %s)"
                        % ("batch" if self.done_batches == 1 else "%d batches" % self.done_batches, per, start, human(map_s + screen_s),
                           human(map_s), self.lanes, "" if self.lanes == 1 else "s", human(screen_s))}


# ---- deferring test files to a later warm-up ------------------------------------------------------

DEFERRED = "deferred.json"      # in <cache>/warm/: test files a warm-up deferred and none has mapped since


def choose_deferred(files, counts, known, patterns, slowest, mapped):
    """Test files to leave out of this warm-up: those matching a pattern (a path or an fnmatch
    pattern, relative to the repo), and the `slowest` slowest by measured time, else by test count
    times the measured time per test, else by test count. Files that already have a valid map entry
    (`mapped`) cost nothing and are never deferred. Returns (deferred in the order of files, notes)."""
    notes, out = [], set()
    todo = [f for f in files if f not in mapped]
    for pat in patterns or ():
        hit = [f for f in files if f == pat or fnmatch.fnmatch(f, pat)]
        if not hit:
            notes.append("--defer %s matches no test file that reaches the code" % pat)
        kept = [f for f in hit if f in mapped]
        if kept:
            notes.append("--defer %s: %d matching test file%s already mapped, so kept" % (pat, len(kept), "" if len(kept) == 1 else "s"))
        out |= {f for f in hit if f not in mapped}
    if slowest:
        n_known = sum(counts.get(f, 0) for f in known)
        per = sum(known.values()) / n_known if n_known else None
        secs = lambda f: known.get(f, counts.get(f, 0) * per) if per else counts.get(f, 0)
        out |= set(sorted((f for f in todo if f not in out), key=lambda f: (-secs(f), f))[:slowest])
    return [f for f in files if f in out], notes


def deferred_path(cache_base):
    return os.path.join(cache_base, "warm", DEFERRED)


def read_deferred(cache_base):
    try:
        with open(deferred_path(cache_base)) as fh:
            return list(json.load(fh).get("files", []))
    except (OSError, ValueError, AttributeError):
        return []


def write_deferred(cache_base, files, xc):
    """Keep the files deferred now or before that still have no valid map entry."""
    if not cache_base:
        return []
    keep = sorted(f for f in set(read_deferred(cache_base)) | set(files) if xc is None or xc.get_map(f) is None)
    p = deferred_path(cache_base)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w") as fh:
        json.dump({"files": keep, "updated": time.time()}, fh)
    os.replace(tmp, p)
    return keep


# ---- the per-file times report ----------------------------------------------------------------------

def times_rows(counts, here, known, deferred, mapped_now):
    """One row per test file: seconds its tests took, and where the number comes from."""
    n_known = sum(counts.get(f, 0) for f in list(here) + list(known))
    per = (sum(here.values()) + sum(known.values())) / n_known if n_known else None
    rows = []
    for f in counts:
        if f in here:
            src, sec = "mapped in this run", here[f]
        elif f in known:
            src, sec = "mapped on an earlier warm-up", known[f]
        else:
            src = "deferred" if f in deferred else ("mapped in this run" if f in mapped_now else "not mapped yet")
            sec = counts[f] * per if per else None
            src += "" if sec is None else " (estimate: tests x %.2f s)" % per
        rows.append({"file": f, "tests": counts[f], "seconds": None if sec is None else round(sec, 2), "source": src,
                     "deferred": f in deferred})
    rows.sort(key=lambda r: (-(r["seconds"] or 0.0), r["file"]))
    return rows


def write_times(cache_base, extra_path, rows, state, commit):
    """<cache>/warm/mapping-times.json and .txt (the latest warm-up), and a copy at extra_path
    (.json or text). Returns the paths written."""
    head = {"state": state, "commit": commit, "updated": time.time(), "test_files": len(rows),
            "note": "seconds = the time a test file's tests took while mapping (start-up not included)"}
    text = ["dyetb warm: mapping time per test file (seconds its tests took; start-up not included)",
            "commit %s, %d test files, slowest first" % (commit or "?", len(rows)), ""]
    text += ["%10s  %6s  %-60s  %s" % ("seconds", "tests", "test file", "source")]
    for r in rows:
        text.append("%10s  %6d  %-60s  %s" % ("?" if r["seconds"] is None else "%.1f" % r["seconds"], r["tests"], r["file"],
                                             r["source"]))
    out = []
    targets = []
    if cache_base:
        d = os.path.join(cache_base, "warm")
        os.makedirs(d, exist_ok=True)
        targets += [os.path.join(d, "mapping-times.json"), os.path.join(d, "mapping-times.txt")]
    if extra_path:
        targets.append(extra_path)
    for p in targets:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
            with open(p, "w") as fh:
                if p.endswith(".json"):
                    json.dump({**head, "files": rows}, fh, indent=1)
                else:
                    fh.write("\n".join(text) + "\n")
            out.append(p)
        except OSError:
            pass
    return out
