"""Cross-commit cache (D-050 item 8): map and screening results keyed on file content, not on
the commit, so a new commit redoes only what its changes touch.

Map, one entry per test file. Key: dyetb version, Python, installed packages, the test file's
content, the content of every conftest.py pytest loads for it, and the repo's pytest
configuration files. The entry records, for the tests in that file, their clean results and
which lines of every project source file they ran, and the content of each source file they
ran. It is used again only if each of those source files is unchanged. So a test file whose
tests ran a changed file is mapped again; one whose tests never ran it is not.

Screening, one entry per test. Same key (the test's own file, its conftest files, the
configuration). Only "passed in every screening run" is kept; a test that was set aside is
always screened again.

Lines that run when a module is imported are kept per source file content.

Risks (also in the README):
 1. A test can change because of a source file it never ran inside a test: code that runs when a
    module is imported (a registration, a module-level constant used elsewhere), or a call made
    through dynamic dispatch. Its old map entry is then used although its coverage or result
    changed.
 2. A test can turn flaky because of a source change while its own file is unchanged; its old
    screening result would say it is reliable.
What covers them: every break is judged by running the tests on the new code. A test that
catches a break is run again on unchanged code (the kill re-check), which sets aside a test that
now fails there. Before a "no test noticed" is reported, the tests behind it whose screening came
from this cache are screened again, three runs on the new code (check.py, the survivor guard). Not
covered: a line wrongly reported as "no test runs" because of risk 1.
"""
import hashlib
import json
import os
import sys

from . import CACHE_FORMAT, __version__
from .gitdiff import is_test_path
from .workspace import IGNORE_DIRS

CONFIG_FILES = ("pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini")


def env_key():
    h = hashlib.sha256(("dyetb %s/%d|py %s|" % (__version__, CACHE_FORMAT, sys.version)).encode())
    try:
        from importlib import metadata
        dists = sorted("%s==%s" % (d.metadata["Name"], d.version) for d in metadata.distributions())
    except Exception:  # noqa: BLE001
        dists = []
    h.update("\n".join(dists).encode())
    return h.hexdigest()[:24]


class XCache:
    def __init__(self, cache_root, ws_root, enabled=True):
        self.root = ws_root
        self.dir = os.path.join(cache_root, "xc", env_key()) if (cache_root and enabled) else None
        self._sha = {}
        self.map_hits = self.map_misses = self.screen_hits = self.screen_misses = 0
        self.sources = sorted(self._sources()) if self.dir else []

    @property
    def on(self):
        return self.dir is not None

    def _sources(self):
        for dirpath, dirnames, files in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS and d != ".dyetb" and not d.startswith("."))
            for f in files:
                if f.endswith(".py") and f != "conftest.py":
                    rel = os.path.relpath(os.path.join(dirpath, f), self.root).replace(os.sep, "/")
                    if not is_test_path(rel):
                        yield rel

    def sha(self, rel):
        if rel not in self._sha:
            try:
                with open(os.path.join(self.root, rel), "rb") as fh:
                    self._sha[rel] = hashlib.sha256(fh.read()).hexdigest()[:20]
            except OSError:
                self._sha[rel] = None
        return self._sha[rel]

    def file_key(self, test_file):
        parts = [test_file, self.sha(test_file) or "-"]
        d = os.path.dirname(test_file)
        chain = []
        while True:
            chain.append(os.path.join(d, "conftest.py") if d else "conftest.py")
            if not d:
                break
            d = os.path.dirname(d)
        for c in sorted(chain):
            parts.append("%s=%s" % (c, self.sha(c) or "-"))
        for c in CONFIG_FILES:
            parts.append("%s=%s" % (c, self.sha(c) or "-"))
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]

    def _path(self, kind, key):
        return os.path.join(self.dir, kind, key[:2], key + ".json")

    def _get(self, kind, key):
        p = self._path(kind, key)
        try:
            with open(p) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def _put(self, kind, key, value):
        p = self._path(kind, key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + ".tmp", "w") as fh:
            json.dump(value, fh)
        os.replace(p + ".tmp", p)

    # ---- map entries ----------------------------------------------------------------------
    def get_map(self, test_file):
        if not self.on:
            return None
        e = self._get("map", self.file_key(test_file))
        if e is None or any(self.sha(r) != h for r, h in e.get("deps", {}).items()):
            self.map_misses += 1
            return None
        self.map_hits += 1
        return e

    def put_map(self, test_file, entry):
        if self.on:
            entry = dict(entry)
            entry["deps"] = {r: self.sha(r) for r in entry.get("lines", {})}
            self._put("map", self.file_key(test_file), entry)

    def get_imp(self, rel):
        if not self.on or self.sha(rel) is None:
            return None
        e = self._get("imp", hashlib.sha256(("%s|%s" % (rel, self.sha(rel))).encode()).hexdigest()[:24])
        return None if e is None else set(e)

    def put_imp(self, rel, lines):
        if self.on and self.sha(rel) is not None:
            self._put("imp", hashlib.sha256(("%s|%s" % (rel, self.sha(rel))).encode()).hexdigest()[:24], sorted(lines))

    # ---- screening ------------------------------------------------------------------------
    def _skey(self, nodeid):
        return hashlib.sha256((self.file_key(nodeid.split("::", 1)[0]) + "|" + nodeid).encode()).hexdigest()[:24]

    def screened_ok(self, nodeid):
        if not self.on:
            return False
        ok = self._get("screen", self._skey(nodeid)) is not None
        if ok:
            self.screen_hits += 1
        else:
            self.screen_misses += 1
        return ok

    def put_screened_ok(self, nodeid):
        if self.on:
            self._put("screen", self._skey(nodeid), {"passed_every_run": True})

    def stats(self):
        return {"map_hits": self.map_hits, "map_misses": self.map_misses,
                "screen_hits": self.screen_hits, "screen_misses": self.screen_misses}
