"""pytest plugin that applies a plan of `dyetb select` or `dyetb reuse` (DYETB_PLAN): tests in its `skip` list are
deselected, the others run in the plan's order when DYETB_PLAN_ORDER=1. A test the plan does not name runs.
A plan that cannot be read, or that was made for another tree (DYETB_PLAN_TREE), deselects nothing."""
import json
import os
import sys

import pytest


def _plan(args):
    p = os.environ.get("DYETB_PLAN")
    if not p:
        return None
    try:
        with open(p) as fh:
            d = json.load(fh)
        want = os.environ.get("DYETB_PLAN_TREE")
        if want and (d.get("head") or {}).get("tree") != want:
            raise ValueError("made for tree %s, this is %s" % ((d.get("head") or {}).get("tree"), want))
        from .envid import options
        if d["skip"] and options(args) != d.get("options"):
            raise ValueError("made for the pytest options %s, these are %s" % (d.get("options"), options(args)))
        return set(d["skip"]), {t["id"]: i for i, t in enumerate(d["run"]["tests"])}
    except (OSError, ValueError, KeyError, TypeError) as e:
        print("dyetb: the plan %s is not used, every test runs (%s)" % (p, e), file=sys.stderr)
        return None


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(session, config, items):
    got = _plan(config.invocation_params.args)
    if got is None:
        return
    skip, order = got
    root = os.path.realpath(os.environ.get("DYETB_RECORD_ROOT") or str(config.invocation_params.dir))
    rootdir = os.path.realpath(str(config.rootpath))

    def nid(it):
        if root == rootdir:
            return it.nodeid
        f, sep, rest = it.nodeid.partition("::")
        return os.path.relpath(os.path.join(rootdir, f), root).replace(os.sep, "/") + sep + rest
    drop = [it for it in items if nid(it) in skip]
    keep = [it for it in items if nid(it) not in skip]
    if os.environ.get("DYETB_PLAN_ORDER") == "1":
        keep.sort(key=lambda it: order.get(nid(it), -1))
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep
