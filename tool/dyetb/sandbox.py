"""Run an isolated dyetb command in a disposable local Linux container.

The container receives an archive over stdin and emits a single size-limited JSON
report. There are no host bind mounts, writable report directories or API keys.
"""
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid

from .workspace import IGNORE_DIRS


class SandboxError(RuntimeError):
    """No usable result. Never fall back to executing test code on the host."""


class SandboxTimeout(SandboxError):
    """Wall-clock allowance exhausted."""


_MAX_INPUT = 256 * 1024 * 1024
_MAX_REPORT = 16 * 1024 * 1024
_SKIP = IGNORE_DIRS | {"env", "secrets", "credentials", "id_rsa", "id_ed25519", "id_ecdsa",
                       "dist", "build", "site-packages", "private_key"}
_SECRET = re.compile(r"(^|[._-])(credentials?|secrets?|tokens?|passwords?|private[-_]key|env)([._-]|$)"
                     r"|\.(pem|key|p12|pfx|jks|kdbx|sqlite3?|db|pyc)$", re.I)


def _allowed(name):
    if name in {".dyetb.toml", ".gitignore", ".coveragerc"}:
        return True
    return not (name.startswith(".") or name.lower() in _SKIP
                or (not name.endswith((".py", ".pyi")) and _SECRET.search(name)))


def _left(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise SandboxTimeout("sandbox budget exhausted")
    return seconds


def _snapshot(stream, root, files, deadline, include_git):
    """Copy ordinary files only, never following symlinks or special files."""
    if not root.is_dir():
        raise SandboxError("sandbox project must be a directory")
    added = set()

    def add(name, size, mode, reader):
        _left(deadline)
        if stream.tell() + size > _MAX_INPUT or len(added) >= 100000:
            raise SandboxError("sandbox input exceeds size or file limit")
        if name in added:
            raise SandboxError("sandbox draft would overwrite an existing file")
        info = tarfile.TarInfo(name)
        info.size = size
        info.mode = 0o755 if mode & 0o111 else 0o644
        archive.addfile(info, reader)
        added.add(name)

    def visit(path, git=False):
        _left(deadline)
        for node in os.scandir(path):
            metadata = git or (include_git and path == root and node.name == ".git")
            if metadata:
                if node.name in ("hooks", "logs", "modules", "worktrees", "lfs"):
                    continue
            elif not _allowed(node.name):
                continue
            item = Path(node.path)
            if node.is_symlink():
                raise SandboxError("sandbox input contains a symlink; supply a regular-file snapshot")
            if node.is_dir(follow_symlinks=False):
                visit(item, metadata)
            elif node.is_file(follow_symlinks=False):
                fd = os.open(item, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as reader:
                    st = os.fstat(reader.fileno())
                    if not stat.S_ISREG(st.st_mode):
                        raise SandboxError("sandbox input changed while copying")
                    add(item.relative_to(root).as_posix(), st.st_size, st.st_mode, reader)
            else:
                raise SandboxError("sandbox input contains a special file")

    with tarfile.open(fileobj=stream, mode="w") as archive:
        visit(root)
        for name, value in files.items():
            path = PurePosixPath(name)
            if (not path.parts or path.is_absolute() or path.as_posix() != str(name)
                    or "\\" in str(name) or "\0" in str(name)
                    or not all(_allowed(part) for part in path.parts)):
                raise SandboxError("invalid sandbox draft path")
            data = value.encode("utf-8") if isinstance(value, str) else value
            add(path.as_posix(), len(data), 0o644, io.BytesIO(data))
    stream.seek(0)


# Only the image's installed dyetb is invoked. Test code and all temporary files
# remain inside the container. Discard console output, including pytest logs.
_RUNNER = """
import os, subprocess, sys, tarfile, tempfile
from pathlib import Path
os.environ.clear()
os.environ.update(PATH=os.path.dirname(sys.executable)+os.pathsep+os.defpath, HOME='/tmp',
                  TMPDIR='/tmp', PYTHONDONTWRITEBYTECODE='1', LANG='C.UTF-8')
with tempfile.TemporaryDirectory() as work:
    root = Path(work) / 'project'
    root.mkdir()
    with tarfile.open(fileobj=sys.stdin.buffer, mode='r|') as src:
        src.extractall(root, filter='data')
    report = Path(work) / 'result.json'
    proc = subprocess.run([sys.executable, '-I', '-m', 'dyetb', *sys.argv[1:], '--json', str(report)],
                          cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not report.is_file() or report.is_symlink():
        sys.exit(120)
    with report.open('rb') as fh:
        sys.stdout.buffer.write(fh.read(16777217))
    sys.exit(proc.returncode)
"""


def _docker(deadline):
    endpoint = os.environ.get("DOCKER_HOST")
    if not endpoint:
        endpoint = subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            timeout=_left(deadline), stderr=subprocess.DEVNULL, text=True).strip()
    if not endpoint.startswith("unix:///"):
        raise SandboxError("sandbox requires a local Docker Unix socket")
    return ["docker", "--host", endpoint]


def _execute(docker, stream, image, args, deadline):
    name = "dyetb-" + uuid.uuid4().hex
    # Docker client proxy defaults may contain credentials. Override them rather
    # than inheriting user configuration into the container.
    proxies = [flag for key in ("http_proxy", "https_proxy", "all_proxy", "ftp_proxy", "no_proxy")
               for var in (key, key.upper()) for flag in ("--env", var + "=")]
    command = [*docker, "run", "--rm", "--name", name, "--pull=never", "--interactive",
               "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
               "--user=65534:65534", "--pids-limit=128", "--memory=2g", "--memory-swap=2g",
               "--cpus=2", "--ulimit", "nofile=1024:1024", "--ulimit", "core=0:0", "--log-driver=none",
               "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=1g,mode=1777", "--workdir=/tmp", *proxies,
               "--entrypoint=python", image, "-I", "-c", _RUNNER, *args]
    # Stream at most the report limit even if the image malfunctions. Kill the
    # daemon-side container separately when a local Docker client is interrupted.
    remaining = _left(deadline)
    with subprocess.Popen(command, stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        timer = threading.Timer(remaining, proc.kill)
        timer.start()
        try:
            raw = proc.stdout.read(_MAX_REPORT + 1)
            if len(raw) > _MAX_REPORT:
                raise SandboxError("sandbox report exceeds 16 MiB")
            rc = proc.wait(timeout=_left(deadline))
            _left(deadline)
        except BaseException:
            proc.kill()
            try:
                subprocess.run([*docker, "rm", "-f", name], timeout=5,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as exc:
                raise SandboxError(f"unable to confirm cleanup of {name}") from exc
            raise
        finally:
            timer.cancel()
    if rc not in (0, 1, 2, 3, 4):
        raise SandboxError(f"sandbox execution failed (exit {rc}); check local Docker, image and limits")
    try:
        report = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise SandboxError("sandbox did not produce a readable report") from exc
    if (not isinstance(report, dict) or report.get("schema_version") != 1
            or report.get("tool") != "dyetb " + args[0] or report.get("exit") != rc):
        raise SandboxError("sandbox report does not match the command and exit status")
    return report


def run(root, image, args, timeout, *, files=None, include_git=False):
    """Return a dyetb JSON report. include_git is reserved for synthetic replay snapshots."""
    if not isinstance(image, str) or not re.fullmatch(r"[a-z0-9][a-zA-Z0-9_./:@-]*", image):
        raise SandboxError("choose a local sandbox image explicitly")
    if not args or args[0] not in ("intent", "verify", "check") or any(a.startswith("--json") for a in args):
        raise SandboxError("unsupported sandbox command")
    if include_git and args[0] != "check":
        raise SandboxError("only replay checks may include synthetic Git metadata")
    if not math.isfinite(timeout) or timeout <= 0:
        raise SandboxTimeout("sandbox needs a positive time allowance")
    deadline = time.monotonic() + timeout
    try:
        docker = _docker(deadline)
        with tempfile.TemporaryFile() as stream:
            _snapshot(stream, Path(root).resolve(), files or {}, deadline, include_git)
            return _execute(docker, stream, image, args, deadline)
    except subprocess.TimeoutExpired as exc:
        raise SandboxTimeout("sandbox budget exhausted") from exc
    except (OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        raise SandboxError("could not prepare or start the local Docker sandbox") from exc
