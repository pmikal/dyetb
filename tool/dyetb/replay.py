"""Re-run the mutation check on isolated, first-parent Git snapshots."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__
from .observe import digest, measurement


def _git(root, *args, deadline, data=None, output=subprocess.PIPE):
    # Avoid inherited worktree pointers, hooks, external filters and partial-clone fetches.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise subprocess.TimeoutExpired("git", 0)
    p = subprocess.run(["git", "-C", str(root), "-c", "core.hooksPath=" + os.devnull, *args],
                       env=env, input=data if isinstance(data, bytes) else None,
                       stdin=None if isinstance(data, bytes) else data,
                       stdout=output, stderr=subprocess.PIPE, timeout=seconds)
    if p.returncode:
        raise RuntimeError(f"git {args[0]} failed: {p.stderr.decode(errors='replace')[-500:]}")
    return p.stdout


def snapshot(root, commit, dest, *, timeout=120, base=None):
    """Populate a new directory with exact tracked blobs and standalone shallow Git metadata.

    A private object pack avoids local clones' hard links, alternates, remote URLs and
    worktree bookkeeping. Only the requested revision and optional diff base are copied.
    """
    deadline = time.monotonic() + timeout
    dest = Path(dest)
    objects = set()
    for rev in [commit] + ([base] if base else []):
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", rev):
            raise ValueError("use full Git commit IDs for snapshots")
        objects.add(rev.encode())
        objects.add(_git(root, "rev-parse", "--verify", rev + "^{tree}", deadline=deadline).strip())
        entries = _git(root, "ls-tree", "-r", "-t", "-z", rev, deadline=deadline)
        for entry in entries.split(b"\x00"):
            if not entry:
                continue
            mode, kind, oid = entry.split(b"\t", 1)[0].split()
            if mode == b"120000" or kind == b"commit":
                raise ValueError("snapshot contains symlinks or submodules")
            objects.add(oid)
    dest.mkdir(mode=0o700)
    fmt = "sha256" if len(commit) == 64 else "sha1"
    _git(dest, "init", "-q", "--template=", "--object-format=" + fmt, deadline=deadline)
    with tempfile.TemporaryFile() as pack:
        _git(root, "pack-objects", "--stdout", "-q", deadline=deadline,
             data=b"\n".join(sorted(objects)) + b"\n", output=pack)
        pack.seek(0)
        _git(dest, "index-pack", "--stdin", deadline=deadline, data=pack)
    (dest / ".git" / "shallow").write_text(commit + "\n")
    _git(dest, "update-ref", "--no-deref", "HEAD", commit, deadline=deadline)
    _git(dest, "read-tree", commit, deadline=deadline)
    _git(dest, "checkout-index", "--all", deadline=deadline)


def add_parser(sub):
    from .cli import parse_duration
    p = sub.add_parser("replay", help="inventory or measure first-parent changes from local Git history")
    p.add_argument("path", nargs="?", type=Path, default=Path("."))
    p.add_argument("--since", default="90d", help="days back (90d) or UTC date (YYYY-MM-DD)")
    p.add_argument("--ref", default="HEAD")
    p.add_argument("--out", type=Path, help="private run directory (default PATH/.dyetb/replay)")
    p.add_argument("--limit", type=int, help="maximum new attempts this invocation, newest first")
    p.add_argument("--budget", type=parse_duration, default=3600, help="total time target (default 1h)")
    p.add_argument("--per-commit", type=parse_duration, default=300, help="time target per change (default 5m)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--trusted-local", "--trust-history", action="store_true", help="execute trusted historical tests on this host")
    mode.add_argument("--image", help="local Docker image for isolated execution (default without runtime: inventory)")
    p.set_defaults(handler=run)


def _since(value):
    if re.fullmatch(r"[1-9][0-9]*d", value):
        start = datetime.now(timezone.utc) - timedelta(days=int(value[:-1]))
    else:
        start = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return start.isoformat(timespec="seconds")


def _atomic(path, obj):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(obj, stream, sort_keys=True, indent=1)
        stream.write("\n")
    os.replace(stream.name, path)


def _fingerprint(a):
    # Include the implementation source during previews where versions may not change.
    import hashlib
    from importlib.metadata import distributions
    h = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        h.update(path.read_bytes())
    if a.trusted_local:
        h.update(sys.version.encode())
        h.update(str(sorted((str(d.metadata["Name"]), d.version) for d in distributions())).encode())
        h.update(os.environ.get("PYTEST_ADDOPTS", "").encode())
    h.update(str((a.image, float(a.per_commit))).encode())
    return h.hexdigest()[:16]


def _check(repo, base, image, deadline):
    remaining = deadline - time.monotonic()
    if remaining < 0.1:
        raise subprocess.TimeoutExpired("snapshot", 0)
    args = ["check", "--base", base, "--quiet", "--no-fork", "--no-cache",
            "--budget", f"{remaining:.3f}s"]
    if image:
        from .sandbox import SandboxTimeout, run as sandbox
        try:
            return sandbox(repo, image, args, remaining, include_git=True)
        except SandboxTimeout as exc:
            raise subprocess.TimeoutExpired("sandbox", remaining) from exc
    # Don't try to import dyetb from the historical tree.
    output = repo.parent / "check.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    cmd = [sys.executable, "-m", "dyetb", *args, str(repo), "--json", str(output)]
    p = subprocess.run(cmd, cwd=repo.parent, env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, timeout=remaining)
    if not output.is_file():
        raise RuntimeError(f"check exited {p.returncode}: {p.stderr.decode(errors='replace')[-500:]}")
    report = json.loads(output.read_text())
    if report.get("exit") != p.returncode:
        raise RuntimeError("check and report exit statuses differ")
    return report


def _attempt(root, entry, folder, a, deadline, fingerprint):
    start = time.monotonic()
    head, base = entry["head_sha"], entry["base"]
    ts = datetime.now(timezone.utc).isoformat()
    phase = "snapshot"
    try:
        with tempfile.TemporaryDirectory(prefix="dyetb-replay-") as work:
            repo = Path(work) / "repo"
            snapshot(root, head, repo, timeout=deadline - start, base=base)
            phase = "check"
            report = _check(repo, base, a.image, deadline)
            data = measurement(report, report["exit"])
    except (OSError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, ValueError) as exc:
        report = {"error": str(exc), "phase": phase, "exit": 2}
        data = measurement({}, None)
        data.update(error_phase=phase, reason=phase + "_error")
        if isinstance(exc, subprocess.TimeoutExpired):
            data.update(reason=phase + "_timeout", budget_exhausted=True)
    uid = uuid.uuid4().hex
    data.update(schema_version=1, version=__version__, timestamp=ts, run_id=uid,
                group="replay", revision_id=digest(head)[:24], pr_id=digest("replay:" + head)[:24],
                replay_fingerprint=fingerprint, sample=100, budget_s=round(deadline - start, 3),
                wall_s=round(time.monotonic() - start, 3))
    report.update(schema_version=1, group="replay", run_id=uid, locator={"head_sha": head, "base": base})
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _atomic(folder / "report.json", report)
    _atomic(folder / "metrics.json", data)
    return data


def _replay(a):
    start = time.monotonic()
    deadline = start + a.budget
    if a.budget <= 0 or a.per_commit <= 0 or (a.limit is not None and a.limit < 1):
        raise ValueError("budgets and limits must be positive")
    root = a.path.resolve()
    out = (a.out or root / ".dyetb/replay").resolve()
    if _git(root, "rev-parse", "--show-prefix", deadline=deadline).strip():
        raise ValueError("replay takes the Git repository root")
    since = _since(a.since)
    ref = _git(root, "rev-parse", "--verify", "--end-of-options", a.ref + "^{commit}", deadline=deadline).strip().decode()
    shallow = _git(root, "rev-parse", "--is-shallow-repository", deadline=deadline).strip() == b"true"
    history = _git(root, "log", "--first-parent", "--min-parents=1", "--no-show-signature",
                   "--since-as-filter=" + since, "--format=%H %P", ref, "--", deadline=deadline)
    records = [{"head_sha": parts[0], "base": parts[1], "status": "pending"}
               for parts in (line.split() for line in history.decode().splitlines())]
    mode = "container" if a.image else "trusted-local" if a.trusted_local else "inventory"
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    fingerprint = _fingerprint(a) if mode != "inventory" else None
    attempted = reused = 0
    for entry in records:
        if not fingerprint:
            break
        folder = out / "runs" / entry["head_sha"]
        previous = folder / "metrics.json"
        if previous.exists():
            data = json.loads(previous.read_text())
            if (data.get("schema_version") != 1 or data.get("revision_id") != digest(entry["head_sha"])[:24]
                    or data.get("replay_fingerprint") != fingerprint or not (folder / "report.json").is_file()):
                raise ValueError("incompatible results in --out, choose a fresh directory")
            reused += 1
        else:
            now = time.monotonic()
            if now >= deadline or (a.limit is not None and attempted - reused >= a.limit):
                continue
            data = _attempt(root, entry, folder, a, min(deadline, now + a.per_commit), fingerprint)
        attempted += 1
        entry.update(status=data["status"], reason=data["reason"], run_id=data["run_id"], budget_exhausted=data["budget_exhausted"],
                     judged=data["judged"], findings=len(data["findings"]))
    statuses = Counter(r["status"] for r in records)
    exhausted = bool(statuses["pending"] and fingerprint and time.monotonic() >= deadline)
    judged = sum(r.get("judged", 0) > 0 for r in records)
    timed_out = sum(bool(r.get("budget_exhausted")) for r in records)
    code = 2 if statuses["error"] else 3 if exhausted else 4 if not records or (fingerprint and not judged) else 0
    report = dict(tool="dyetb replay", schema_version=1, version=__version__, mode=mode,
                  since=since, ref=ref, shallow=shallow, total=len(records), attempted=attempted,
                  reused=reused, remaining=statuses["pending"], statuses=dict(statuses),
                  judged_commits=judged, budget_exhausted_commits=timed_out,
                  findings=sum(r.get("findings", 0) for r in records),
                  wall_s=round(time.monotonic() - start, 3), budget_exhausted=exhausted, records=records, exit=code)
    _atomic(out / "replay.json", report)
    print(f"Replay {mode}  {len(records)} commits, {attempted} attempted ({reused} reused), "
          f"{report['judged_commits']} with verdicts, {report['findings']} findings, {statuses['pending']} pending")
    if shallow:
        print("Shallow history. Commits beyond the local boundary are missing.")
    if not fingerprint:
        print("Inventory only. Specify --image IMAGE or --trusted-local to execute historical tests.")
    return code


def run(args):
    try:
        return _replay(args)
    except (OSError, OverflowError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"dyetb replay could not run: {exc}", file=sys.stderr)
        return 2
