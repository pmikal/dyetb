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
import threading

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
        self.lock = threading.Lock()

    def batch(self, files, tests, startup_s):
        """files: the batch's test files; tests: {nodeid: {"duration"}}; startup_s: run wall minus test time."""
        with self.lock:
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
