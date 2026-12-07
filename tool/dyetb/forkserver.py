"""Fork server: start each break's test run from an already-loaded process, so each run skips the cost of importing pytest and the suite's dependencies.

The server runs inside the private copy (cwd = copy root, same environment as a normal run).
At start it imports pytest and the third-party modules the suite loaded in the map run, but
never the project's own modules: those must be imported fresh in every child, after the break
has been written to disk. Then, per request, it forks; the child runs pytest.main() and exits.

Protocol: one JSON object per line on stdin, one JSON reply per line on stdout.
  {"preload": [module names]}                  -> {"ok": true, "loaded": n, "failed": n}
  {"run": {"args": [...], "env": {...}, "timeout": s, "log": path}}
                                               -> {"rc": int, "timed_out": bool, "wall": s}

Stale bytecode: the parent starts with PYTHONDONTWRITEBYTECODE=1 and an empty
PYTHONPYCACHEPREFIX (see workspace.py), and it never imports a project module, so no child
can inherit an old copy of the code under test.
"""
import importlib
import json
import os
import signal
import sys
import time


def _preload(names):
    loaded = failed = 0
    for name in names:
        if name in sys.modules:
            continue
        try:
            importlib.import_module(name)
            loaded += 1
        except BaseException:  # noqa: BLE001 - a module that will not preload is simply imported in the child
            failed += 1
    return loaded, failed


def _run(req, out):
    t0 = time.perf_counter()
    pid = os.fork()
    if pid == 0:  # child
        try:
            os.setpgid(0, 0)
            fd = os.open(req.get("log") or os.devnull, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
            os.environ.update(req.get("env", {}))
            if req.get("cwd"):
                os.chdir(req["cwd"])       # a configured test root may start pytest in its own folder
            import pytest
            rc = pytest.main(req["args"])
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(int(rc) if isinstance(rc, int) else int(getattr(rc, "value", 1)))
        except SystemExit as e:
            os._exit(e.code if isinstance(e.code, int) else 1)
        except BaseException:  # noqa: BLE001
            os._exit(99)
    timeout = req.get("timeout")
    deadline = t0 + timeout if timeout else None
    timed_out, status = False, 0
    while True:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
        if deadline and time.perf_counter() > deadline:
            timed_out = True
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
            break
        time.sleep(0.005)
    rc = os.waitstatus_to_exitcode(status) if not timed_out else -9
    out.write(json.dumps({"rc": rc, "timed_out": timed_out, "wall": time.perf_counter() - t0}) + "\n")
    out.flush()


def main():
    out = sys.stdout
    sys.stdout = sys.stderr  # stray prints from preloaded modules must not corrupt the protocol
    import pytest  # noqa: F401
    for line in sys.stdin:
        req = json.loads(line)
        if "preload" in req:
            loaded, failed = _preload(req["preload"])
            root = req.get("forbid_root")
            bad = sorted(n for n, m in list(sys.modules.items())
                         if root and getattr(m, "__file__", None) and os.path.realpath(m.__file__).startswith(root))
            out.write(json.dumps({"ok": True, "loaded": loaded, "failed": failed, "contaminated": bad}) + "\n")
            out.flush()
        elif "run" in req:
            _run(req["run"], out)
        elif req.get("quit"):
            break


if __name__ == "__main__":
    main()
