"""Identity of the environment a test ran in: interpreter, platform, installed packages. No environment
variable values are stored: only the names a test read (recorder), and, for names the configuration declares
(`[tool.dyetb] reuse_env`), a keyed digest when DYETB_KEY is set."""
import hashlib
import hmac
import json
import os
import platform
import sys


def packages():
    from importlib import metadata
    out = set()
    for d in metadata.distributions():
        try:
            n = d.metadata["Name"]
            if n:
                direct = d.read_text("direct_url.json") or ""
                editable = '"editable": true' in direct
                out.add("%s==%s%s" % (n.lower().replace("_", "-"), "editable" if editable else d.version, ""))
        except Exception:  # noqa: BLE001
            out.add("?")
    return sorted(out)


# options that choose, order, split or report tests, and do not change what a test does
NEUTRAL = ("-q", "-v", "-x", "-s", "-r", "-n", "-k", "-m", "-l", "--quiet", "--verbose", "--exitfirst", "--maxfail", "--tb", "--durations",
           "--junit", "--cov", "--no-cov", "--dist", "--numprocesses", "--maxprocesses", "--color", "--lf", "--ff", "--last-failed",
           "--failed-first", "--nf", "--sw", "--stepwise", "--co", "--collect-only", "--deselect", "--ignore", "--split", "--group", "--store-durations",
           "--shard", "--num-shards", "--rootdir", "--basetemp", "--cache-clear", "--no-header", "--no-summary", "--show", "--full-trace",
           "--report-log", "--html", "--self-contained-html", "--timeout", "--session-timeout", "--strict-markers", "--strict-config")
SETTINGS = ("TZ", "LANG", "LC_ALL", "LC_CTYPE", "PYTHONHASHSEED", "PYTHONUTF8", "PYTHONOPTIMIZE", "PYTHONWARNINGS", "PYTHONDEVMODE")


def options(args):
    """The pytest options that can change an outcome, with the value that follows them (`-p x`, `-W error`)."""
    import shlex
    out, args = [], shlex.split(os.environ.get("PYTEST_ADDOPTS", "")) + [str(a) for a in args]
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if not a.startswith("-") or a == "--":
            continue
        val = None
        if a in ("-p", "-W", "-o", "-c", "--override-ini", "--import-mode", "--pythonwarnings", "--config-file") and i < len(args):
            val, i = args[i], i + 1
        if a.startswith("-") and not a.startswith("--") and len(a) > 2 and a[1] in "pWo":
            a, val = a[:2], a[2:]
        if any(a == n or a.startswith(n + "=") or (n.startswith("--") and a.startswith(n)) or (len(n) == 2 and not a.startswith("--") and a.startswith(n))
               for n in NEUTRAL) or (a == "-p" and val in ("no:cacheprovider", "no:randomly", "xdist", "pytest_cov")):
            continue
        if val is None and "=" in a:        # a project's own option can carry a secret: only a short digest is kept
            a, _, v = a.partition("=")
            a += "=#" + _h([v])[:8]
        out.append(a if val is None else a + " " + val)
    return sorted(set(out))


def environment(root, args=None):
    """`base` names the interpreter, platform, packages, locale-like settings and declared variables; `id` adds the pytest
    options. args None: only the base is known (a plan made outside pytest)."""
    pk = packages()
    e = {"python": platform.python_version(), "impl": sys.implementation.name, "abi": getattr(sys, "abiflags", ""),
         "platform": "%s-%s" % (sys.platform, platform.machine()), "packages": len(pk),
         "packages_sha": _h(pk), "settings_sha": _h("%s=%s" % (n, os.environ.get(n)) for n in SETTINGS)}
    key = os.environ.get("DYETB_KEY")
    # without a key no digest is stored (a short value could be guessed back from one): the variable stays undeclared
    e["vars"] = {n: hmac.new(key.encode(), ("%s=%s" % (n, os.environ.get(n))).encode(), "sha256").hexdigest()[:20]
                 for n in declared_env(root)} if key else {}
    e["base"] = _h([json.dumps(e, sort_keys=True)])
    e["options"] = options(args or [])
    e["id"] = _h([e["base"], *e["options"]])
    e["packages_known"] = "?" not in pk
    return e


def _h(parts):
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:20]


def declared_env(root):
    """`reuse_env` of [tool.dyetb], or DYETB_REUSE_ENV (comma-separated names)."""
    names = [n for n in os.environ.get("DYETB_REUSE_ENV", "").split(",") if n]
    try:
        import tomllib
        with open(os.path.join(root, "pyproject.toml"), "rb") as fh:
            names += list(((tomllib.load(fh).get("tool") or {}).get("dyetb") or {}).get("reuse_env") or ())
    except (ImportError, OSError, ValueError, AttributeError):
        pass
    return sorted(set(map(str, names)))
