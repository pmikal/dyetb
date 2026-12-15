"""Sharded warm-up: `dyetb warm --shard K/N` maps one of N balanced parts of the test files, and
`dyetb warm --merge DIR...` combines the shards' caches into one.

The split depends only on what collection found (the test files that reach the code and their
test counts) and the seed, so every shard of one commit computes the same split without talking
to the others. Balanced by test count: the files, in an order the seed shuffles, are sorted by
test count, largest first, and each goes to the part with the fewest tests so far (ties: the
lower part). Every test file is in exactly one part.

Merging copies every cache file a shard wrote that the target does not have. Entries are keyed on
content (xcache.py) or on the exact state (mapping.py), so the same key holds the same result in
every shard; nothing is overwritten. One exception: the lines a source file runs outside any test
depend on which test files a process collected, so for those the merge keeps the union, as a
single warm-up does. A last `dyetb warm` without --shard then maps whatever no
shard finished (a shard cut by its budget) and checks the whole.
"""
import json
import os
import random
import shutil
import sys

from .warmstatus import STATUS_DIR


def parse_shard(text):
    """'K/N' -> (K, N), with 1 <= K <= N."""
    try:
        k, n = (int(x) for x in text.split("/"))
    except ValueError:
        raise ValueError("--shard takes K/N, for example 2/4") from None
    if not 1 <= k <= n:
        raise ValueError("--shard K/N needs 1 <= K <= N (got %s)" % text)
    return k, n


def split(files, collected, n, seed=0):
    """N parts of `files` (lists, each in the order of `files`), balanced by test count."""
    count = {f: 0 for f in files}
    for nid in collected:
        f = nid.split("::", 1)[0]
        if f in count:
            count[f] += 1
    order = sorted(files)
    random.Random(seed).shuffle(order)
    order.sort(key=lambda f: -count[f])         # stable: equal counts keep the seeded order
    load, parts = [0] * n, [set() for _ in range(n)]
    for f in order:
        i = min(range(n), key=lambda j: (load[j], j))
        parts[i].add(f)
        load[i] += max(1, count[f])
    return [[f for f in files if f in p] for p in parts]


def merge(sources, target, out=None):
    """Copy every cache file of each source cache folder that target lacks. Returns counts."""
    out = out or sys.stdout
    counts = {"map": 0, "screen": 0, "imp": 0, "imp_widened": 0, "per_commit": 0, "status": 0, "same": 0}
    envs = set()
    for src in sources:
        if not os.path.isdir(src):
            raise FileNotFoundError("no cache folder at %s" % src)
        for dirpath, _, files in os.walk(src):
            rel_dir = os.path.relpath(dirpath, src)
            parts = [] if rel_dir == "." else rel_dir.split(os.sep)
            for f in files:
                if f.endswith(".tmp"):
                    continue
                dst = os.path.join(target, rel_dir, f)
                if parts[:1] == ["xc"] and len(parts) >= 2:
                    envs.add(parts[1])
                if os.path.exists(dst):
                    if parts[:1] == ["xc"] and len(parts) >= 3 and parts[2] == "imp":
                        # lines run outside any test: the union over every shard (xcache.put_imp)
                        with open(dst) as fh:
                            have = set(json.load(fh))
                        with open(os.path.join(dirpath, f)) as fh:
                            more = set(json.load(fh)) - have
                        if more:
                            tmp = "%s.%d.tmp" % (dst, os.getpid())
                            with open(tmp, "w") as fh:
                                json.dump(sorted(have | more), fh)
                            os.replace(tmp, dst)
                            counts["imp_widened"] += 1
                            continue
                    counts["same"] += 1
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp = "%s.%d.tmp" % (dst, os.getpid())
                shutil.copyfile(os.path.join(dirpath, f), tmp)
                os.replace(tmp, dst)
                if parts[:1] == ["xc"] and len(parts) >= 3 and parts[2] in ("map", "screen", "imp"):
                    counts[parts[2]] += 1
                elif parts[:1] == ["xc"] and len(parts) >= 3 and parts[2] in ("mapname", "colx"):
                    pass        # bookkeeping: which entry a test file had last, the collection index
                elif parts[:1] == [STATUS_DIR]:
                    counts["status"] += 1
                else:
                    counts["per_commit"] += 1
    counts["environments"] = len(envs)
    return counts


def run_merge(sources, target, out=None):
    out = out or sys.stdout
    try:
        c = merge(sources, target, out)
    except (OSError, FileNotFoundError) as e:
        print("dyetb could not run: %s" % e, file=out)
        return 2
    print("dyetb warm --merge: %d shard cache%s into %s: %d map entries (test files), %d screening entries (tests), "
          "%d import-line entries and %d per-commit entries added; %d already there."
          % (len(sources), "" if len(sources) == 1 else "s", target, c["map"], c["screen"], c["imp"], c["per_commit"], c["same"]),
          file=out)
    if c["environments"] > 1:
        print("  The shards ran with %d different environments (Python or installed packages). Entries are kept per "
              "environment: only those matching the run that uses this cache count." % c["environments"], file=out)
    print("  Next: dyetb warm without --shard, with this cache. It maps only what no shard mapped and says whether "
          "the warm-up is complete.", file=out)
    return 0
