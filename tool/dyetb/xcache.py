"""Cross-commit cache: map and screening results keyed on file content, not on
the commit, so a new commit redoes only what its changes touch.

Map, one entry per test file. Key: the cache format, Python, installed packages, the test file's
content, the content of every conftest.py pytest loads for it, and the repo's pytest
configuration files. The entry records, for the tests in that file, their clean results and
which lines of every project source file they ran, and the content of the files it depends on:
each source file its tests ran, each module the test file imports at module level, and the
package __init__.py files on the way to all of those. It is used again only if each of those is
unchanged. Nothing else counts: a file added to a shared folder, or changed but not run or imported
by this test file, leaves the entry valid. A new module is noticed through the __init__.py or the
module that imports it, which changes too. (Format 5 also kept the file list of every folder holding
one of those files; on a large repo that made most entries invalid within days of ordinary merges.)

Screening, one entry per test. Same key (the test's own file, its conftest files, the
configuration). Only "passed in every screening run" is kept; a test that was set aside is
always screened again.

Lines that run when a module is imported are kept per source file content.

Risks (also in the README):
 1. A test can change because of a source file it never ran or imported: a module loaded by name
    (an entry point, a plugin path in configuration, a folder scanned with pkgutil or importlib with
    no __init__.py change), or a call made through dynamic dispatch. Its old map entry is then used although its coverage
    or result changed.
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
import threading
import sys

from . import CACHE_FORMAT, __version__
from .gitdiff import is_test_path
from .workspace import IGNORE_DIRS

CONFIG_FILES = ("pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini")


# The cache key once held dyetb's version. It no longer depends on it: a new dyetb reuses a cache
# unless CACHE_FORMAT changed (bump it whenever what a cache entry means changes). The key keeps
# this fixed text where the version was, so caches written by dyetb 0.1.0 keep their keys.
KEY_SEED = "0.1.0"
SELF = "dyetb"
INFO = "cache-info.json"     # in the cache folder: what each environment that used it was keyed on


def packages():
    """{name: version} of the installed distributions, dyetb itself left out (so neither a new
    dyetb version nor a new commit of it changes the key)."""
    try:
        from importlib import metadata
        out = {}
        for d in metadata.distributions():
            name = d.metadata["Name"]
            if name:
                out[name] = d.version
        return out
    except Exception:  # noqa: BLE001
        return {}


def _dist_lines():
    """The installed distributions as the key has always listed them (duplicates kept), with
    dyetb's own version replaced by KEY_SEED."""
    try:
        from importlib import metadata
        return sorted("%s==%s" % (d.metadata["Name"], KEY_SEED if str(d.metadata["Name"]).lower() == SELF else d.version)
                      for d in metadata.distributions())
    except Exception:  # noqa: BLE001
        return []


# pyproject.toml's part of an entry's key leaves these out (the narrow key): [project] metadata and dependency
# lists, and [dependency-groups]. What they change at test time is the installed packages, and the environment
# key (env_key: Python and every installed distribution) covers those once the job installs them before dyetb
# runs. Everything else stays in the key: the [tool.*] tables pytest and its plugins read, entry points,
# scripts, the build system.
NARROW_DROP = ("name", "version", "description", "readme", "requires-python", "license", "license-files",
               "authors", "maintainers", "keywords", "classifiers", "urls", "dependencies", "optional-dependencies")


def narrow_pyproject(raw):
    """The narrow key's hash of a pyproject.toml's content ("n" + 19 hex digits), or None if it cannot be
    read as TOML (the key then uses the file's own hash)."""
    try:
        import tomllib
        d = tomllib.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001  (no tomllib before Python 3.11, or not valid TOML)
        return None
    d = dict(d)
    proj = {k: v for k, v in (d.get("project") or {}).items() if k not in NARROW_DROP}
    d.pop("project", None)
    d.pop("dependency-groups", None)
    if proj:
        d["project"] = proj
    return "n" + hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:19]


def key_mode(root):
    """("narrow", None) when pyproject.toml's key can leave out the [project] metadata and dependency lists:
    the installed packages can be listed (the environment key fingerprints them) and every test root runs
    pytest in dyetb's own interpreter (the environment those packages are in). Else ("file", why): the old
    key, the file's own content."""
    if not packages():
        return "file", "the installed packages could not be listed"
    try:
        import tomllib  # noqa: F401
    except ImportError:
        return "file", "this Python has no tomllib"
    try:
        from .config import load
        cfg = load(root)
    except Exception:  # noqa: BLE001
        return "file", "the dyetb configuration could not be read"
    if any(not r.in_process for r in (cfg.roots or ())):
        return "file", "a test root runs pytest with its own command, outside the environment dyetb fingerprints"
    return "narrow", None


def key_prefix():
    return "dyetb %s/%d|py %s|" % (KEY_SEED, CACHE_FORMAT, sys.version)


def env_key():
    h = hashlib.sha256(key_prefix().encode())
    h.update("\n".join(_dist_lines()).encode())
    return h.hexdigest()[:24]


def cache_info():
    """What a cache is keyed on, as recorded next to it."""
    return {"format": CACHE_FORMAT, "python": sys.version, "packages": {n: v for n, v in packages().items()
                                                                       if n.lower() != SELF},
            "dyetb": __version__, "env_key": env_key()}


def reuse(cache_base):
    """Whether this run reuses the cache at cache_base, and why: (verdict, sentence, details).
    verdict: "reused", "empty" or "discarded". A cache written for another key is kept on disk
    (another job may still use it) but not read."""
    import time
    cur = cache_info()
    xd = os.path.join(cache_base, "xc")
    mine = os.path.isdir(os.path.join(xd, cur["env_key"]))
    others = sorted(d for d in (os.listdir(xd) if os.path.isdir(xd) else []) if d != cur["env_key"])
    try:
        with open(os.path.join(cache_base, INFO)) as fh:
            seen = json.load(fh).get("environments") or {}
    except (OSError, ValueError, AttributeError):
        seen = {}
    # the record to explain a discard by: the latest environment with this cache format, else the latest
    hist = sorted(seen.values(), key=lambda e: e.get("updated", 0), reverse=True)
    prev = seen.get(cur["env_key"]) or next((e for e in hist if e.get("format") == CACHE_FORMAT), None) \
        or (hist[0] if hist else None)
    det = {"cache_dir": cache_base, "format": CACHE_FORMAT, "env_key": cur["env_key"], "previous": None}
    if prev:
        det["previous"] = {k: prev.get(k) for k in ("format", "dyetb", "env_key", "updated")}
    if mine:
        by = prev.get("dyetb") if prev and prev.get("env_key") == cur["env_key"] else None
        verdict, msg = "reused", "cache reused: %s (cache format %d, the same Python and installed packages%s)" % (
            cache_base, CACHE_FORMAT, "; written by dyetb %s, this is dyetb %s" % (by, __version__) if by and by != __version__ else "")
    elif not others:
        verdict, msg = "empty", "cache empty: nothing stored at %s yet" % cache_base
    else:
        why = []
        if prev and prev.get("env_key") != cur["env_key"]:
            if prev.get("format") != CACHE_FORMAT:
                why.append("it was written in cache format %s and this dyetb reads format %d" % (prev.get("format"), CACHE_FORMAT))
            if prev.get("python") != cur["python"]:
                why.append("it was written with Python %s and this run uses %s" % (
                    (prev.get("python") or "?").split()[0], sys.version.split()[0]) if (prev.get("python") or "").split()[:1]
                    != sys.version.split()[:1] else "it was written with another build of Python %s" % sys.version.split()[0])
            a, b = prev.get("packages") or {}, cur["packages"]
            ch = ["%s %s -> %s" % (n, a[n], b[n]) for n in sorted(set(a) & set(b)) if a[n] != b[n]]
            ch += ["%s %s added" % (n, b[n]) for n in sorted(set(b) - set(a))]
            ch += ["%s %s removed" % (n, a[n]) for n in sorted(set(a) - set(b))]
            if ch:
                why.append("the installed packages changed (%s%s)" % (", ".join(ch[:5]), " and %d more" % (len(ch) - 5) if len(ch) > 5 else ""))
            det["changed_packages"] = ch
        if not why:
            why.append("it was written by an older dyetb, or with a Python or installed packages this run does not have "
                       "(no record of which)")
        verdict, msg = "discarded", "cache discarded: the cache at %s is not reused, because %s. It is kept on disk; this run starts empty" % (
            cache_base, "; and ".join(why))
        det["why"] = why
    det["verdict"] = verdict
    try:
        os.makedirs(cache_base, exist_ok=True)
        tmp = os.path.join(cache_base, "%s.%d.tmp" % (INFO, os.getpid()))
        seen[cur["env_key"]] = {**cur, "updated": time.time()}
        with open(tmp, "w") as fh:
            json.dump({"environments": seen, "latest": cur["env_key"]}, fh)
        os.replace(tmp, os.path.join(cache_base, INFO))
    except OSError:
        pass
    return verdict, msg, det


class XCache:
    def __init__(self, cache_root, ws_root, enabled=True):
        self.root = ws_root
        self.dir = os.path.join(cache_root, "xc", env_key()) if (cache_root and enabled) else None
        self._sha = {}
        self._imp_lock = threading.Lock()
        self.graph = None       # the run's ImportGraph (check.py sets it): an entry depends on its test file's imports
        self.map_hits = self.map_misses = self.screen_hits = self.screen_misses = 0
        self.invalid = {}       # test file -> the files whose change made its stored entry invalid (invalidation)
        self.valid = set()      # test files whose stored entry was valid when looked up
        self.first = {}         # test file -> its first lookup this run: None (reused) or why not ({"reason", "files"})
        self.src_root = None    # the repo itself (check.py sets it): git says what changed when the cache has no record
        self.cache_root = cache_root
        self._since = None
        self.key_mode, self.key_mode_why = key_mode(ws_root) if self.dir else ("file", None)
        self._ksha = {}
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

    def key_sha(self, rel):
        """A key file's hash: its content, except pyproject.toml under the narrow key (narrow_pyproject)."""
        if rel != "pyproject.toml" or self.key_mode != "narrow":
            return self.sha(rel)
        if rel not in self._ksha:
            h = None
            try:
                with open(os.path.join(self.root, rel), "rb") as fh:
                    h = narrow_pyproject(fh.read())
            except OSError:
                pass
            self._ksha[rel] = h or self.sha(rel)
        return self._ksha[rel]

    def key_parts(self, test_file, legacy=False):
        """The files a test file's entry is stored under, with their content: the test file, the
        conftest.py files over it, the config files."""
        parts = [(test_file, self.sha(test_file))]
        d = os.path.dirname(test_file)
        chain = []
        while True:
            chain.append(os.path.join(d, "conftest.py") if d else "conftest.py")
            if not d:
                break
            d = os.path.dirname(d)
        parts += [(c, self.sha(c)) for c in sorted(chain)]
        parts += [(c, self.sha(c) if legacy else self.key_sha(c)) for c in CONFIG_FILES]
        return parts

    def file_key(self, test_file, legacy=False):
        """legacy: the key as dyetb wrote it before the narrow key (pyproject.toml by its whole content)."""
        parts = self.key_parts(test_file, legacy)
        s = [parts[0][0], parts[0][1] or "-"] + ["%s=%s" % (c, h or "-") for c, h in parts[1:]]
        return hashlib.sha256("|".join(s).encode()).hexdigest()[:24]

    def _name_key(self, test_file):
        return hashlib.sha256(("name|" + test_file).encode()).hexdigest()[:24]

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
        tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())     # writers in parallel never share one
        with open(tmp, "w") as fh:
            json.dump(value, fh)
        os.replace(tmp, p)

    # ---- map entries ----------------------------------------------------------------------
    def import_deps(self, test_file, ran=()):
        """Files a test file's map depends on besides those its tests ran (`ran`): the modules its
        module-level imports name, and the package __init__.py files on the way to each of those and
        of every file it ran (importing a.b.c runs a/__init__.py and a/b/__init__.py). Not the whole
        import closure: in a large repo a package __init__.py often imports hundreds of modules, and
        depending on all of them made almost every entry invalid on every commit."""
        direct = set(self.graph._imports_of(test_file, top_only=True)) if self.graph is not None else set()
        out = set(direct)
        for f in set(ran) | direct:
            d = os.path.dirname(f)
            while d:
                out.add(d + "/__init__.py")
                d = os.path.dirname(d)
        out.discard(test_file)
        return out

    def get_map(self, test_file):
        """A test file's map entry, while it is valid: its own key (the test file, the conftest.py
        files over it, the config files) and the content of every file it depends on are unchanged:
        the files its tests ran, the modules it imports, and the package __init__.py files on the way
        (import_deps). A file added or changed elsewhere, even in the same folder, leaves the entry
        valid, unless one of those files changes too (an __init__.py that imports a new module does).
        Lines a file's import ran at collection are kept only while that file is unchanged; a
        changed one's are dropped from the entry, not the entry itself."""
        if not self.on:
            return None
        e = self._get("map", self.file_key(test_file))
        if e is None and self._legacy():
            # stored under the key before the narrow key: still valid if the same, and moved to the new key
            e = self._get("map", self.file_key(test_file, legacy=True))
            if e is not None and not any(self.sha(r) != h for r, h in e.get("deps", {}).items()):
                e = dict(e)
                e["key_parts"] = {r: h for r, h in self.key_parts(test_file)}
                self._put("map", self.file_key(test_file), e)
                self._put("mapname", self._name_key(test_file), {"key": self.file_key(test_file)})
        if e is None or any(self.sha(r) != h for r, h in e.get("deps", {}).items()):
            self.map_misses += 1
            if test_file not in self.first:
                why = self._why_not_reused(test_file, e)
                self.first[test_file] = why
                self.invalid[test_file] = why["files"] if why["reason"] in ("changed", "key") else None
            return None
        cs = e.get("collect_sha", {})
        if any(self.sha(r) != cs.get(r) for r in e.get("collect", {})):
            e["collect"] = {r: v for r, v in e["collect"].items() if self.sha(r) == cs.get(r)}
        self.map_hits += 1
        self.valid.add(test_file)
        self.first.setdefault(test_file, None)
        return e

    def put_map(self, test_file, entry):
        if self.on:
            entry = dict(entry)
            ran = set(entry.get("lines", {}))
            used = ran | self.import_deps(test_file, ran)
            used.discard(test_file)
            entry["deps"] = {r: self.sha(r) for r in sorted(used)}
            entry["collect_sha"] = {r: self.sha(r) for r in sorted(entry.get("collect", {}))}
            entry["key_parts"] = {r: h for r, h in self.key_parts(test_file)}
            key = self.file_key(test_file)
            self._put("map", key, entry)
            # the last entry stored for this test file, by name: when the key changes (the test file,
            # a conftest.py or a config file changed), it says which file did (invalidation)
            self._put("mapname", self._name_key(test_file), {"key": key})

    def _why_not_reused(self, test_file, e):
        """Why a test file's map entry is not reused: {"reason", "files"}. Reasons:
        changed: a file it depends on changed or was deleted (files: those);
        key: the test file, a conftest.py over it or a config file changed (files: those);
        entry missing: the name record points to an entry no longer in the cache;
        environment: an entry is stored only under another Python or other installed packages;
        new test file: not in the repo at the cache's last warm-up;
        (for these and the next three, files is the test file itself)
        never mapped: no entry was stored for it (never mapped, deferred, cut by a budget, or none of its tests ran).
        Without a name record (an entry stored by an older dyetb), git says which of the test file's key files
        changed since the cache's last warm-up."""
        if e is not None:
            return {"reason": "changed", "files": sorted(r for r, h in e.get("deps", {}).items() if self.sha(r) != h)}
        last = self._get("mapname", self._name_key(test_file))
        if isinstance(last, dict) and last.get("key"):
            old = self._get("map", last["key"])
            if old is None:
                return {"reason": "entry missing", "files": [test_file]}
            kp = sorted(r for r, h in (old.get("key_parts") or {}).items()
                        if (self.key_sha(r) if str(h).startswith("n") and r == "pyproject.toml" else self.sha(r)) != h)
            dp = sorted(r for r, h in old.get("deps", {}).items() if self.sha(r) != h)
            # a changed key drops the entry whatever else changed: only the key's files caused it
            return {"reason": "key", "files": kp} if kp else {"reason": "changed", "files": dp}
        xc_dir = os.path.dirname(self.dir)
        try:
            others = [d for d in os.listdir(xc_dir) if os.path.join(xc_dir, d) != self.dir]
        except OSError:
            others = []
        name = self._name_key(test_file)
        if any(os.path.exists(os.path.join(xc_dir, d, "mapname", name[:2], name + ".json")) for d in others):
            return {"reason": "environment", "files": [test_file]}
        since = self._changed_since()
        if since is not None:
            existed, changed = since
            if test_file not in existed:
                return {"reason": "new test file", "files": [test_file]}
            kp = sorted(r for r, _ in self.key_parts(test_file) if r in changed)
            if kp:
                return {"reason": "key", "files": kp}
        return {"reason": "never mapped", "files": [test_file]}

    def _changed_since(self):
        """(files in the repo at the cache's last warm-up commit, files changed since then), from git; None if
        not known (no warm-up status with a commit, or no git)."""
        if self._since is None:
            self._since = False
            commit = None
            from .warmstatus import STATUS_DIR
            sdir = os.path.join(self.cache_root or "", STATUS_DIR)
            try:
                sts = []
                for f in os.listdir(sdir):
                    if f.endswith(".json"):
                        with open(os.path.join(sdir, f)) as fh:
                            x = json.load(fh)
                        if isinstance(x, dict) and x.get("commit") and "updated" in x:
                            sts.append(x)
                commit = max(sts, key=lambda x: x.get("updated", 0))["commit"] if sts else None
            except (OSError, ValueError):
                pass
            if commit and self.src_root:
                import subprocess

                def g(*a):
                    r = subprocess.run(["git", "-C", self.src_root] + list(a), capture_output=True, text=True)
                    return r.stdout.splitlines() if r.returncode == 0 else None
                existed, changed = g("ls-tree", "-r", "--name-only", commit), g("diff", "--name-only", commit)
                if existed is not None and changed is not None:
                    self._since = (set(existed), set(changed))
        return self._since or None

    REASONS = {"changed": "a file they depend on changed or was deleted",
               "key": "the test file, a conftest.py over it or a config file changed",
               "new test file": "new test files",
               "never mapped": "never mapped before (no entry stored: never selected, deferred, cut by a budget, or none of its tests ran)",
               "environment": "stored only with another Python or other installed packages",
               "entry missing": "their entry is no longer in the cache"}

    def invalidation(self, top=10):
        """Every test file whose map entry this run looked up: how many were reused and, for every one that was
        not, why and the files that caused it (first lookup in this run; xcache._why_not_reused). `entries`,
        `stored`, `files_changed` and `top` count, as before, the stored entries found no longer valid."""
        bad = {f: why["files"] for f, why in self.first.items() if why and why["reason"] in ("changed", "key")}
        count = {}
        for why in bad.values():
            for r in why:
                count[r] = count.get(r, 0) + 1
        ranked = sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))
        reused = sum(1 for w in self.first.values() if w is None)
        by = {}
        for f, w in sorted(self.first.items()):
            if w is None:
                continue
            b = by.setdefault(w["reason"], {"entries": 0, "label": self.REASONS.get(w["reason"], w["reason"]), "_n": {}})
            b["entries"] += 1
            for r in w["files"]:
                b["_n"][r] = b["_n"].get(r, 0) + 1
        for b in by.values():
            rk = sorted(b.pop("_n").items(), key=lambda kv: (-kv[1], kv[0]))
            b["top"] = [{"file": r, "entries": n, "deleted": self.sha(r) is None} for r, n in rk[:top]]
            b["files"] = len(rk)
        # stored: the entries found at the first lookup (reused, or no longer valid); not those this run stored itself
        return {"entries": len(bad), "stored": len(bad) + reused, "files_changed": len(ranked),
                "top": [{"file": r, "entries": n, "deleted": self.sha(r) is None} for r, n in ranked[:top]],
                "looked_up": len(self.first), "reused": reused, "not_reused": len(self.first) - reused,
                "by_reason": by,
                "not_reused_files": {f: w for f, w in sorted(self.first.items()) if w is not None}}

    def get_imp(self, rel):
        if not self.on or self.sha(rel) is None:
            return None
        e = self._get("imp", hashlib.sha256(("%s|%s" % (rel, self.sha(rel))).encode()).hexdigest()[:24])
        return None if e is None else set(e)

    def put_imp(self, rel, lines):
        """Lines run outside any test: what one pytest process ran depends on which test files it
        collected, so the entry keeps the union of every run's lines (as the map built in memory does),
        never only the last run's."""
        if self.on and self.sha(rel) is not None:
            key = hashlib.sha256(("%s|%s" % (rel, self.sha(rel))).encode()).hexdigest()[:24]
            with self._imp_lock:
                old = self._get("imp", key) or []
                self._put("imp", key, sorted(set(old) | set(lines)))

    # ---- screening ------------------------------------------------------------------------
    def _legacy(self):
        """Whether the key before the narrow key differs from this one (so an entry may be stored under it)."""
        return self.key_mode == "narrow" and self.key_sha("pyproject.toml") != self.sha("pyproject.toml")

    def _skey(self, nodeid, legacy=False):
        return hashlib.sha256((self.file_key(nodeid.split("::", 1)[0], legacy) + "|" + nodeid).encode()).hexdigest()[:24]

    def screened_ok(self, nodeid):
        if not self.on:
            return False
        ok = self._get("screen", self._skey(nodeid)) is not None
        if not ok and self._legacy() and self._get("screen", self._skey(nodeid, legacy=True)) is not None:
            ok = True
            self._put("screen", self._skey(nodeid), {"passed_every_run": True})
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
