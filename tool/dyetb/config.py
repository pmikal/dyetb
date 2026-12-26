"""Optional project configuration: `[tool.dyetb]` in the repo's pyproject.toml, or a `.dyetb.toml`
file (the same keys, at the top level). Configuration wins over detection. With none, dyetb
detects everything itself and says what it detected in one line of the report.

    source = ["src/svc_a", "lib"]        # the code to check; a changed file elsewhere is listed, not checked
    arid_calls = ["myapp.audit.*"]        # calls not worth a test (filter rules)
    disable_rules = []                    # filter rules to turn off, by name

    [[tool.dyetb.roots]]                  # in .dyetb.toml: [[roots]]
    path = "svc_a"                        # a test root: its tests run in a pytest process of their own
    command = ["python", "-m", "pytest", "-p", "svc_a.testing.plugin"]   # default: python -m pytest
    cwd = "svc_a"                         # the folder pytest starts in (default: the repo root)

When roots are given, only test files under them are used; a test file elsewhere that imports the
changed code is listed with the reason. Every path is relative to the folder dyetb was given.
"""
import os
import shlex
import sys
from dataclasses import dataclass, field

FILE_NAME = ".dyetb.toml"
TOP_KEYS = {"reuse_env", "source", "roots", "arid_calls", "disable_rules", "test_timeout"}
ROOT_KEYS = {"path", "command", "cwd"}
DEFAULT_COMMAND = ("python", "-m", "pytest")
_OUR_PYTHON = {"python", "python3"}


class ConfigError(Exception):
    """The configuration cannot be used. dyetb stops with exit 2 and this message."""


@dataclass
class Root:
    path: str                      # "" = the whole folder dyetb was given
    command: tuple = DEFAULT_COMMAND
    cwd: str = ""                  # "" = the folder dyetb was given

    @property
    def in_process(self):
        """`python -m pytest ...` (or python3): dyetb's own interpreter, so the fork server can run it."""
        c = self.command
        return len(c) >= 3 and c[0] in _OUR_PYTHON and c[1] == "-m" and c[2] == "pytest"

    @property
    def pytest_args(self):
        """Arguments the command gives pytest itself (after `python -m pytest`)."""
        return tuple(self.command[3:]) if self.in_process else ()

    def argv(self):
        """The program to start, before any pytest argument: dyetb's own interpreter for
        `python -m pytest ...` (its pytest_args are passed with dyetb's own), else the command as given."""
        return [sys.executable, "-m", "pytest"] if self.in_process else list(self.command)

    def describe(self):
        bits = [self.path or "the repo root"]
        if tuple(self.command) != DEFAULT_COMMAND:
            bits.append("command: %s" % " ".join(shlex.quote(c) for c in self.command))
        if self.cwd:
            bits.append("started in %s" % self.cwd)
        return bits[0] + (" (%s)" % ", ".join(bits[1:]) if len(bits) > 1 else "")


@dataclass
class Config:
    where: str = None              # ".dyetb.toml", "pyproject.toml [tool.dyetb]", or None (no configuration)
    roots: list = None             # [Root] or None (detected)
    source: list = None            # [folder or file] or None (detected: every .py file outside tests)
    raw: dict = field(default_factory=dict)

    def get(self, key, default=None):
        return self.raw.get(key, default)

    def is_source(self, rel):
        """None when no source paths are configured (use detection)."""
        if self.source is None:
            return None
        return any(_under(rel, s) for s in self.source)

    def root_of(self, rel):
        """The configured root `rel` is under (the innermost), or None."""
        got = [r for r in self.roots or () if _under(rel, r.path)]
        return max(got, key=lambda r: len(r.path)) if got else None


def _under(rel, folder):
    return folder == "" or rel == folder or rel.startswith(folder.rstrip("/") + "/")


def _toml(path):
    try:
        import tomllib
    except ImportError:                 # Python 3.10
        try:
            import tomli as tomllib
        except ImportError:
            tomllib = None
    with open(path, "rb") as fh:
        raw = fh.read()
    if tomllib is None:
        if os.path.basename(path) == FILE_NAME or b"[tool.dyetb" in raw:
            raise ConfigError("%s: reading the dyetb configuration needs Python 3.11 or later, or the tomli package" % path)
        return {}
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ConfigError("%s is not valid TOML: %s" % (path, e))


def load(root):
    """The configuration of the folder `root`. Raises ConfigError if it cannot be used."""
    root = os.path.abspath(root)
    own = os.path.join(root, FILE_NAME)
    pyproject = os.path.join(root, "pyproject.toml")
    from_py = _toml(pyproject).get("tool", {}).get("dyetb") if os.path.exists(pyproject) else None
    if os.path.exists(own):
        if from_py:
            raise ConfigError("both %s and [tool.dyetb] in pyproject.toml configure dyetb; keep one" % FILE_NAME)
        raw, where = _toml(own), FILE_NAME
    elif from_py is not None:
        raw, where = from_py, "pyproject.toml [tool.dyetb]"
    else:
        return Config()
    if not isinstance(raw, dict):
        raise ConfigError("%s: the dyetb configuration must be a table" % where)
    bad = sorted(set(raw) - TOP_KEYS)
    if bad:
        raise ConfigError("%s: unknown key%s %s (known: %s)" % (where, "s" if len(bad) > 1 else "", ", ".join(bad),
                                                               ", ".join(sorted(TOP_KEYS))))
    cfg = Config(where=where, raw=raw)
    tt = raw.get("test_timeout")
    if tt is not None and (isinstance(tt, bool) or not isinstance(tt, (int, float)) or tt < 0):
        raise ConfigError("%s: test_timeout is a number of seconds, 0 for no per-test timeout (not %r)" % (where, tt))
    if "source" in raw:
        cfg.source = [_path(root, where, "source", p, must_exist=True) for p in _strings(where, "source", raw["source"])]
        if not cfg.source:
            raise ConfigError("%s: source is empty; leave it out to use detection" % where)
    if "roots" in raw:
        roots = raw["roots"]
        if not isinstance(roots, list) or not roots or not all(isinstance(r, dict) for r in roots):
            raise ConfigError("%s: roots must be a non-empty list of tables ([[%sroots]])"
                              % (where, "tool.dyetb." if where.startswith("pyproject") else ""))
        cfg.roots = []
        for i, r in enumerate(roots):
            what = "roots[%d]" % i
            bad = sorted(set(r) - ROOT_KEYS)
            if bad:
                raise ConfigError("%s: %s: unknown key%s %s (known: %s)" % (where, what, "s" if len(bad) > 1 else "",
                                                                         ", ".join(bad), ", ".join(sorted(ROOT_KEYS))))
            if "path" not in r:
                raise ConfigError("%s: %s needs a path" % (where, what))
            path = _path(root, where, what + ".path", r["path"], must_exist=True, folder=True)
            cmd = r.get("command", list(DEFAULT_COMMAND))
            if isinstance(cmd, str):
                cmd = shlex.split(cmd)
            cmd = tuple(_strings(where, what + ".command", cmd))
            if not cmd:
                raise ConfigError("%s: %s.command is empty" % (where, what))
            cwd = _path(root, where, what + ".cwd", r.get("cwd", ""), must_exist=True, folder=True)
            cfg.roots.append(Root(path=path, command=cmd, cwd=cwd))
        paths = [x.path for x in cfg.roots]
        dup = sorted({p for p in paths if paths.count(p) > 1})
        if dup:
            raise ConfigError("%s: the same root is given twice: %s" % (where, ", ".join(p or "." for p in dup)))
    for k in ("arid_calls", "disable_rules"):
        if k in raw:
            _strings(where, k, raw[k])
    return cfg


def _strings(where, key, v):
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) for x in v):
        raise ConfigError("%s: %s must be a string or a list of strings" % (where, key))
    return list(v)


def _path(root, where, key, p, must_exist=False, folder=False):
    if not isinstance(p, str):
        raise ConfigError("%s: %s must be a string" % (where, key))
    if os.path.isabs(p):
        raise ConfigError("%s: %s = %r must be relative to %s" % (where, key, p, root))
    norm = os.path.normpath(p).replace(os.sep, "/")
    if norm == ".":
        norm = ""
    if norm == ".." or norm.startswith("../"):
        raise ConfigError("%s: %s = %r is outside %s" % (where, key, p, root))
    full = os.path.join(root, norm)
    if must_exist and not os.path.exists(full):
        raise ConfigError("%s: %s = %r does not exist" % (where, key, p))
    if folder and not os.path.isdir(full):
        raise ConfigError("%s: %s = %r is not a folder" % (where, key, p))
    return norm
