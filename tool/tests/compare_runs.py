"""Compare two regression runs (e.g. before and after the rename to dyetb). The old name is mapped to
the new one in every string, and timing-only fields are dropped; everything else must be identical.
Usage: python compare_runs.py PRE_DIR POST_DIR  -> prints one line per file, exit 0 only if all match."""
import json, os, re, sys

OLD = "t" + "ft"   # the old name, built so a text rename of the repo cannot rewrite it

DROP = {"wall_s", "timing", "phases", "timeout_s", "duration", "durations", "startup", "copy_s", "total_s",
        "fork_server", "cache", "root", "elapsed_s", "wall", "per_break_timeout_s", "engine"}
TIMEISH = re.compile(r"(_s|_ms|_seconds|_time)$")


def norm(x):
    if isinstance(x, dict):
        return {norm(k): norm(v) for k, v in sorted(x.items()) if k not in DROP and not TIMEISH.search(k)}
    if isinstance(x, list):
        return [norm(v) for v in x]
    if isinstance(x, str):
        s = x.replace(OLD.upper(), "DYETB").replace(OLD.title(), "Dyetb").replace(OLD, "dyetb")
        s = re.sub(r"/tmp/[A-Za-z0-9_.-]*dyetb-[A-Za-z0-9_]+", "/tmp/<tmp>", s)
        s = re.sub(r"\b\d+(\.\d+)? ?(s|ms|seconds?|minutes?)\b", "<t>", s)
        return s
    if isinstance(x, float):
        return round(x, 6)
    return x


def text_norm(t):
    t = t.replace(OLD.upper(), "DYETB").replace(OLD.title(), "Dyetb").replace(OLD, "dyetb")
    t = re.sub(r"\d+(\.\d+)? ?(s|ms|seconds?|minutes?|min)\b", "<t>", t)
    t = re.sub(r"/tmp/[A-Za-z0-9_.-]+", "/tmp/<tmp>", t)
    return t


pre, post = sys.argv[1], sys.argv[2]
ok = True
for d, _, names in sorted(os.walk(pre)):
    for n in sorted(names):
        a = os.path.join(d, n); rel = os.path.relpath(a, pre); b = os.path.join(post, rel)
        if n.endswith(".log") or "mutants" in rel.split(os.sep):
            continue
        if not os.path.exists(b):
            print("MISSING", rel); ok = False; continue
        if n.endswith(".json"):
            same = norm(json.load(open(a))) == norm(json.load(open(b)))
        else:
            same = text_norm(open(a, errors="replace").read()) == text_norm(open(b, errors="replace").read())
        print("same   " if same else "DIFFERS", rel)
        ok &= same
print("ALL MATCH" if ok else "MISMATCH")
sys.exit(0 if ok else 1)
