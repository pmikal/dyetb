"""Checks for check_cache_compat_case.sh. Usage: check_cache_compat_case.py OUTDIR"""
import json
import os
import sys

from dyetb import CACHE_FORMAT as F

O = sys.argv[1]
fails = []


def ok(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def load(name):
    with open(os.path.join(O, name)) as fh:
        return json.load(fh)


def text(name):
    with open(os.path.join(O, name)) as fh:
        return fh.read()


def line(name, start):
    return next((ln.strip() for ln in text(name).splitlines() if start in ln), "")


def verdict(r):
    return ((r.get("cache") or {}).get("reuse") or {}).get("verdict")


a, b, bi, c, pkg, back, cc = (load(n + ".json") for n in ("a", "b", "b_inst", "c", "pkg", "back", "c_check"))
ok(verdict(a) == "empty" and "cache empty: nothing stored at /tmp/cc yet" in text("a.err") and a["map"]["from_cache"] == 0,
   "first run: the cache is empty, and says so")
ok(verdict(b) == "reused" and b["map"]["from_cache"] == 12 and b["version"] == "0.2.0",
   "another dyetb version and commit reuses the cache: %d of 12 test files from it" % b["map"]["from_cache"])
ok("cache reused: /tmp/cc (cache format %d, the same Python and installed packages; written by dyetb 0.1.0, this is dyetb 0.2.0)" % F
   in text("b.err"), "and says so at start-up: %s" % line("b.err", "cache reused")[:160])
ok(verdict(bi) == "reused" and bi["map"]["from_cache"] == 12, "installed: dyetb 0.2.0 reuses what an installed 0.1.0 wrote")
ok(verdict(c) == "discarded" and c["map"]["from_cache"] == 0, "a new cache format discards it")
ok("because it was written in cache format %d and this dyetb reads format %d" % (F, F + 1) in text("c.err"),
   "and says why: %s" % line("c.err", "cache discarded")[:200])
ok("The stored cache was discarded at start-up: it was written in cache format %d" % F in text("c.txt"), "also in the warm-up summary")
ok(verdict(pkg) == "discarded" and "because the installed packages changed (fakepkg 1.0 added)." in text("pkg.err"),
   "a change in the installed packages discards it, naming the package: %s" % line("pkg.err", "cache discarded")[-120:])
ok(verdict(back) == "reused" and back["map"]["from_cache"] == 12, "the entries were kept on disk: going back reuses them")
ok("The stored cache was discarded: it was written in cache format %d and this dyetb reads format %d." % (F, F + 1) in text("c_check.txt"),
   "dyetb check's Cache line says the cache was discarded and why")
info = json.load(open("/tmp/cc/cache-info.json"))
envs = info.get("environments") or {}
latest = envs.get(info.get("latest")) or {}
ok(len(envs) == 3 and latest.get("format") == F and "packages" in latest and latest.get("dyetb") == "0.1.0",
   "cache-info.json records each environment's format, packages and dyetb (%d environments)" % len(envs))
print("CACHE COMPAT CASE %s" % ("PASS" if not fails else "FAIL"))
sys.exit(1 if fails else 0)
