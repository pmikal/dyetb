"""pytest plugin for the Part A instrument. Load with `-p dyetb_parta.plugin`.

Writes one JSON line per test to --dyetb-out, plus <out>.meta.json for the run.
"""
import json
import os
import platform
import re
import sys
import time

import pytest

from . import monitor as M

from .labels import DIR_WORDS, FILE_WORDS, label_reason, words  # noqa: F401  (D-029)


def pytest_addoption(parser):
    g = parser.getgroup("dyetb-parta", "dyetb Part A isolation instrument")
    g.addoption("--dyetb-mode", choices=["off", "trace", "block"], default="off")
    g.addoption("--dyetb-out", default=None, help="per-test JSON lines file")
    g.addoption("--dyetb-sleep-raise", action="store_true",
                help="block mode only: a real sleep >= 50 ms raises (optional separate run)")
    g.addoption("--dyetb-block-inproc-db", action="store_true",
                help="block mode only: also block sqlite :memory: and sqlite in temp (Group 2 second figure)")
    g.addoption("--dyetb-service", action="append", default=[],
                help="supplied service, host:port or unix:/path (repeatable)")
    g.addoption("--dyetb-cov-source", action="append", default=[], help="coverage source (repeatable)")
    g.addoption("--dyetb-cov-data", default=None, help="coverage data file")
    g.addoption("--dyetb-ci-exclude", default=None,
                help="file of '<nodeid prefix><TAB><CI job>' lines: tests in a separate non-unit CI job "
                     "(recorded as a label; nothing is excluded)")
    # DEV-007 (owner, 2026-11-30): every test counts; labels are recorded as detail only.


class _State:
    def __init__(self, opts):
        self.opts = opts
        self.mon = M.Monitor(mode=opts.dyetb_mode,
                             sleep_raise=opts.dyetb_sleep_raise and opts.dyetb_mode == "block",
                             block_inproc_db=opts.dyetb_block_inproc_db and opts.dyetb_mode == "block",
                             services=opts.dyetb_service)
        self.cov = None
        self.records = []
        self.labels = {}          # nodeid -> label evidence (dir:/marker:/ci-job:/file:word)
        self.label_not_counted = {}
        self.reports = {}
        self.fixture_recs = {}  # id(FixtureDef) -> (FixtureDef, Record of its latest setup)
        self.t_start = time.time()

    def cov_switch(self, ctx):
        if self.cov is not None:
            with self.mon.internal():
                self.cov.switch_context(ctx)


def _start(config_or_early, opts):
    if opts.dyetb_mode == "off" or getattr(config_or_early, "_dyetb", None) is not None:
        return
    st = _State(opts)
    config_or_early._dyetb = st
    if opts.dyetb_cov_source:
        import coverage
        with st.mon.internal():
            st.cov = coverage.Coverage(data_file=opts.dyetb_cov_data or ".coverage.dyetb",
                                       source=opts.dyetb_cov_source, branch=False, config_file=False)
            st.cov.start()
    import tempfile
    tempfile.gettempdir()  # prime: the first call writes a probe file
    st.mon.install()
    _ACTIVE.append(st)


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config, parser, args):
    # Start before conftests import subject code, so import-time lines are measured.
    _start(early_config, early_config.known_args_namespace)


def pytest_configure(config):
    _start(config, config.option)


def _st(config):
    return getattr(config, "_dyetb", None)


def pytest_sessionstart(session):
    st = _st(session.config)
    if st is None:
        return
    with st.mon.internal():
        try:
            st.mon.add_temp_dir(session.config._tmp_path_factory.getbasetemp())
        except Exception:
            pass


def _ci_rules(path):
    rules = []
    if path:
        with open(path) as fh:
            for line in fh:
                line = line.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                prefix, _, job = line.partition("\t")
                rules.append((prefix.strip(), job.strip() or "ci"))
    return rules


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    """Record each test's label (D-029 reading). Nothing is deselected: all tests count (DEV-007)."""
    st = _st(config)
    if st is None:
        return
    rules = _ci_rules(st.opts.dyetb_ci_exclude)
    for it in items:
        reason, note = label_reason(it.nodeid, [m.name for m in it.iter_markers()], rules)
        if note:
            st.label_not_counted[it.nodeid] = note
        if reason:
            st.labels[it.nodeid] = reason


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    st = _st(item.config)
    if st is None:
        yield
        return
    st.cov_switch(item.nodeid)
    st.mon.begin(item.nodeid)
    st.reports[item.nodeid] = []
    t0 = time.perf_counter()
    try:
        yield
    finally:
        dur = time.perf_counter() - t0
        rec = st.mon.end()
        st.cov_switch("")
        st.records.append(_build(item, rec, dur, st))


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_fixture_setup(fixturedef, request):
    """Shared fixtures (scope wider than function): their setup events go to the
    fixture's own record and count for every test that depends on it (Interpretation 13)."""
    st = _st(request.config)
    if st is None or fixturedef.scope == "function":
        yield
        return
    rec = st.mon.push_fixture(fixturedef.argname)
    try:
        yield
    finally:
        st.mon.pop_fixture(rec)
        st.fixture_recs[id(fixturedef)] = (fixturedef, rec)


def _used_fixturedefs(item):
    """FixtureDefs this test depends on, directly or through other fixtures, autouse included."""
    out = []
    info = getattr(item, "_fixtureinfo", None)
    if info is None:
        return out
    for name in info.names_closure:
        for fd in info.name2fixturedefs.get(name, ()):
            out.append(fd)
    return out


def _phase(name):
    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def hook(item, *a, **k):
        st = _st(item.config)
        if st is not None:
            st.mon.phase = name
        yield
    return hook


pytest_runtest_setup = _phase("setup")
pytest_runtest_call = _phase("call")
pytest_runtest_teardown = _phase("teardown")


_ACTIVE = []  # reports carry no config, so the logreport hook finds the state here


def pytest_runtest_logreport(report):
    st = _ACTIVE[0] if _ACTIVE else None
    if st is not None and report.nodeid in st.reports:
        st.reports[report.nodeid].append(report)


def _outcome(reports):
    phases = {r.when: r for r in reports}
    s, c, t = phases.get("setup"), phases.get("call"), phases.get("teardown")
    if any(r.skipped and not hasattr(r, "wasxfail") for r in reports):
        return "skipped"
    if s is not None and s.failed:
        return "error"
    if c is not None:
        if hasattr(c, "wasxfail"):
            return "xfailed" if c.skipped else "xpassed"
        if c.failed:
            return "failed"
    if t is not None and t.failed:
        return "error"
    return "passed" if c is not None else "error"


def _via_fixture(item, st):
    """Merged record of the shared fixtures this test depends on, from their latest setup.
    Only fixtures whose setup recorded something are listed."""
    seen, fixtures, merged = set(), [], M.Record("via-fixture")
    for fd in _used_fixturedefs(item):
        hit = st.fixture_recs.get(id(fd))
        if hit is None or hit[0] is not fd or id(fd) in seen:
            continue
        seen.add(id(fd))
        frec = hit[1]
        if not (frec.counts or frec.dns or frec.forks):
            continue
        fixtures.append("%s (%s)" % (fd.argname, fd.scope))
        for k, v in frec.counts.items():
            merged.counts[k] = merged.counts.get(k, 0) + v
        for k, v in frec.blocked.items():
            merged.blocked[k] = merged.blocked.get(k, 0) + v
        merged.events.extend(dict(e, fixture=fd.argname) for e in frec.events[:M.MAX_EVENTS - len(merged.events)])
        merged.outside_host = merged.outside_host or frec.outside_host
        merged.dns |= frec.dns
        merged.forks += frec.forks
        merged.sleep_seconds += frec.sleep_seconds
    return fixtures, merged


def _build(item, rec, dur, st):
    nodeid = item.nodeid
    reports = st.reports.pop(nodeid, [])
    out = {"nodeid": nodeid, "label": st.labels.get(nodeid),
           "outcome": _outcome(reports), "duration_s": round(dur, 4),
           "phase_durations": {r.when: round(r.duration, 4) for r in reports}}
    failed = [r for r in reports if r.failed]
    if failed:
        out["failure"] = (failed[0].longreprtext or "")[-600:]
    direct = rec.to_dict()
    fixtures, via = _via_fixture(item, st)
    vd = via.to_dict()
    out.update(direct)
    # Totals: direct and through shared fixtures together (the owner's 5% figure uses both).
    counts = dict(direct["counts"])
    for k, v in vd["counts"].items():
        counts[k] = counts.get(k, 0) + v
    blocked = dict(direct["blocked"])
    for k, v in vd["blocked"].items():
        blocked[k] = blocked.get(k, 0) + v
    kinds = sorted(counts)
    leave = sorted(M.LEAVING.intersection(kinds))
    out.update({
        "kinds": kinds, "counts": counts, "blocked": blocked, "leaves_process": bool(leave), "leave_kinds": leave,
        "contacted_outside_host": direct["contacted_outside_host"] or vd["contacted_outside_host"],
        "loopback_owner_unknown": direct["loopback_owner_unknown"] + vd["loopback_owner_unknown"],
        "loopback_no_listener": direct["loopback_no_listener"] + vd["loopback_no_listener"],
        "dns_lookups": sorted(set(direct["dns_lookups"]) | set(vd["dns_lookups"])),
        "direct": {"kinds": direct["kinds"], "leave_kinds": direct["leave_kinds"],
                   "leaves_process": direct["leaves_process"]},
        "via_fixture": {"fixtures": fixtures, "kinds": vd["kinds"], "leave_kinds": vd["leave_kinds"],
                        "leaves_process": vd["leaves_process"], "events": vd["events"],
                        "sleep_seconds": vd["sleep_seconds"]},
    })
    return out


def pytest_sessionfinish(session, exitstatus):
    st = _st(session.config)
    if st is None or not st.opts.dyetb_out:
        return
    with st.mon.internal():
        out = st.opts.dyetb_out
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w") as fh:
            for r in st.records:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
        import coverage
        meta = {
            "mode": st.opts.dyetb_mode, "sleep_raise": st.mon.sleep_raise,
            "block_kinds": sorted(st.mon.block_kinds), "services": st.opts.dyetb_service,
            "ci_label_file": st.opts.dyetb_ci_exclude,
            "run_index": os.environ.get("DYETB_RUN_INDEX"), "exitstatus": int(exitstatus),
            "labels": st.labels, "label_word_not_counted": st.label_not_counted,
            "outside_tests": st.mon.outside.to_dict(), "temp_dirs": st.mon.temp_dirs,
            "proc_ownership": st.mon.has_proc, "uid": os.getuid(), "pid": os.getpid(),
            "versions": {"python": sys.version.split()[0], "pytest": pytest.__version__,
                         "coverage": coverage.__version__, "platform": platform.platform()},
            "wall_s": round(time.time() - st.t_start, 3),
            "cov_data": st.opts.dyetb_cov_data if st.cov is not None else None,
        }
        with open(out + ".meta.json", "w") as fh:
            json.dump(meta, fh, indent=1, sort_keys=True)


def pytest_unconfigure(config):
    st = _st(config)
    if st is None:
        return
    st.mon.uninstall()
    if st.cov is not None:
        st.cov.stop()
        st.cov.save()
    if st in _ACTIVE:
        _ACTIVE.remove(st)
