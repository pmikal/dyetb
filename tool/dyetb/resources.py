"""Disk and memory, watched like the budget: when either runs out, the run ends with a "not finished"
result that says what ran out, where, and what was used (run_check, exit 3), instead of stopping with
an error and no report.

 - disk: free space on the folders dyetb writes to (the work folder, the cache) below a floor
   (DYETB_MIN_FREE_MB, default 200; 0: not watched), or a write that fails for lack of space.
 - memory: use at or above DYETB_MEMORY_STOP_PCT (default 95; 0: not watched) of the limit. The limit
   is DYETB_MEMORY_LIMIT_MB (dyetb and its test processes together) when set, else the container's
   (cgroup) limit, else the machine's memory (Linux). Also a test process the kernel stopped for
   memory, and a MemoryError in dyetb itself.
 - a stop signal (SIGTERM, as a CI job's time limit sends): the same result, reason "stopped".

budget.check() calls check() in every phase; the wait for a pytest run calls it about once a second."""
import errno
import os
import signal
import subprocess
import sys
import threading
import time

from .budget import BudgetEnded

MB = 1024 * 1024
WORDS = {"disk": "the disk ran out of space", "memory": "memory ran out",
         "stopped": "dyetb was told to stop (a stop signal, as a job's time limit sends)"}


class ResourceEnded(BudgetEnded):
    """kind: "disk", "memory" or "stopped". phase: None when raised while waiting for a pytest run."""
    def __init__(self, phase, kind, detail):
        super().__init__(phase)
        self.kind, self.detail = kind, detail


def _env_num(name, default):
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return float(default)


def _read(path):
    try:
        with open(path) as fh:
            return fh.read()
    except OSError:
        return None


def _field(text, key):
    for ln in (text or "").splitlines():
        p = ln.split()
        if len(p) >= 2 and p[0].rstrip(":") == key:
            try:
                return int(p[1])
            except ValueError:
                return None
    return None


def _tree_rss():
    """Resident memory, in bytes, of this process and every process below it."""
    rows = []
    if os.path.isdir("/proc/self"):
        page = os.sysconf("SC_PAGE_SIZE")
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            s = _read("/proc/%s/stat" % d)
            if not s:
                continue
            try:
                rest = s[s.rindex(")") + 2:].split()
                rows.append((int(d), int(rest[1]), int(rest[21]) * page))
            except (ValueError, IndexError):
                continue
    else:
        try:
            out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        for ln in out.splitlines():
            p = ln.split()
            if len(p) == 3 and all(x.isdigit() for x in p):
                rows.append((int(p[0]), int(p[1]), int(p[2]) * 1024))
    kids = {}
    for pid, ppid, _ in rows:
        kids.setdefault(ppid, []).append(pid)
    rss = {pid: r for pid, _, r in rows}
    total, todo, seen = 0, [os.getpid()], set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        total += rss.get(p, 0)
        todo += kids.get(p, [])
    return total


class Guard:
    def __init__(self):
        self.floor = _env_num("DYETB_MIN_FREE_MB", 200) * MB
        self.stop_pct = _env_num("DYETB_MEMORY_STOP_PCT", 95)
        self.paths = []
        self.lock = threading.Lock()
        self.tripped = None             # (kind, detail) once something ran out: every later check raises
        self.last = 0.0
        self.free_start, self.free_min = {}, {}
        self.mem_peak = None
        self.limit, self.limit_from, self._used = self._memory_source()
        self.oom0 = self._oom_kills()
        self._old_term = None

    # ---- memory -----------------------------------------------------------------------------
    def _memory_source(self):
        env = _env_num("DYETB_MEMORY_LIMIT_MB", 0)
        if env > 0:
            return env * MB, "DYETB_MEMORY_LIMIT_MB", _tree_rss
        v2 = (_read("/sys/fs/cgroup/memory.max") or "").strip()
        if v2.isdigit():
            def used():
                cur = (_read("/sys/fs/cgroup/memory.current") or "").strip()
                if not cur.isdigit():
                    return None
                st = _read("/sys/fs/cgroup/memory.stat")      # file cache can be given back; tmpfs (shmem) cannot
                return int(cur) - max(0, (_field(st, "file") or 0) - (_field(st, "shmem") or 0))
            return int(v2), "the container's memory limit", used
        v1 = (_read("/sys/fs/cgroup/memory/memory.limit_in_bytes") or "").strip()
        if v1.isdigit() and int(v1) < 1 << 60:
            def used():
                cur = (_read("/sys/fs/cgroup/memory/memory.usage_in_bytes") or "").strip()
                if not cur.isdigit():
                    return None
                st = _read("/sys/fs/cgroup/memory/memory.stat")
                return int(cur) - max(0, (_field(st, "total_cache") or 0) - (_field(st, "total_shmem") or 0))
            return int(v1), "the container's memory limit", used
        total = _field(_read("/proc/meminfo"), "MemTotal")
        if total:
            def used():
                m = _read("/proc/meminfo")
                avail = _field(m, "MemAvailable")
                return None if avail is None else (total - avail) * 1024
            return total * 1024, "the machine's memory", used
        return None, None, None         # no limit known (macOS): only the peaks the system keeps are reported

    def _oom_kills(self):
        for p, key in (("/sys/fs/cgroup/memory.events", "oom_kill"), ("/sys/fs/cgroup/memory/memory.oom_control", "oom_kill")):
            n = _field(_read(p), key)
            if n is not None:
                return n
        return None

    # ---- disk -------------------------------------------------------------------------------
    def watch(self, path):
        """Watch the free space of the file system that holds `path` (or its nearest existing parent)."""
        p = os.path.abspath(path)
        while p and not os.path.exists(p):
            up = os.path.dirname(p)
            if up == p:
                return
            p = up
        with self.lock:
            if p not in self.paths:
                self.paths.append(p)
        self._disk()

    def _disk(self):
        low = None
        for p in list(self.paths):
            try:
                st = os.statvfs(p)
            except OSError:
                continue
            free = st.f_bavail * st.f_frsize
            dev = "%s:%s" % (st.f_fsid, st.f_blocks) if hasattr(st, "f_fsid") else p
            self.free_start.setdefault(dev, (p, free))
            if dev not in self.free_min or free < self.free_min[dev][1]:
                self.free_min[dev] = (p, free)
            if low is None and self.floor > 0 and free < self.floor:
                low = "%d MB free on the disk that holds %s (dyetb stops below %d MB; DYETB_MIN_FREE_MB sets this)" % (
                    free // MB, p, self.floor // MB)
            elif low is None and free < MB:      # with the floor off, a full disk still ends the run
                low = "the disk that holds %s is full (%d KB free)" % (p, free // 1024)
        return low

    # ---- the check ---------------------------------------------------------------------------
    def trip(self, kind, detail):
        with self.lock:
            if self.tripped is None:
                self.tripped = (kind, detail)

    def check(self, phase=None, force=False):
        if self.tripped is not None:
            raise ResourceEnded(phase, *self.tripped)
        now = time.monotonic()
        if not force and now - self.last < 1.0:
            return
        self.last = now
        low = self._disk()
        if low:
            self.trip("disk", low)
        else:
            used = self._used() if self._used is not None else None
            if used is not None:
                self.mem_peak = max(self.mem_peak or 0, used)
                if self.limit and self.stop_pct > 0 and used >= self.limit * self.stop_pct / 100.0:
                    self.trip("memory", "%d MB in use of %d MB (%s); dyetb stops at %d%% (DYETB_MEMORY_STOP_PCT sets this)" % (
                        used // MB, self.limit // MB, self.limit_from, self.stop_pct))
            n = self._oom_kills()
            if self.tripped is None and n is not None and self.oom0 is not None and n > self.oom0:
                self.trip("memory", "the kernel stopped a process of this run for lack of memory (limit: %s)" % (
                    "%d MB, %s" % (self.limit // MB, self.limit_from) if self.limit else "not known"))
        if self.tripped is not None:
            raise ResourceEnded(phase, *self.tripped)

    def metrics(self):
        self._disk()
        try:
            import resource
            unit = 1 if sys.platform == "darwin" else 1024
            own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit
            kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * unit
        except (ImportError, OSError, ValueError):
            own = kids = None
        mb = lambda v: None if v is None else round(v / MB, 1)      # noqa: E731
        return {"dyetb_peak_memory_mb": mb(own), "largest_test_process_memory_mb": mb(kids),
                "memory_in_use_peak_mb": mb(self.mem_peak), "memory_limit_mb": mb(self.limit),
                "memory_limit_from": self.limit_from, "memory_stop_pct": self.stop_pct,
                "disk": [{"path": self.free_start[d][0], "free_mb_at_start": mb(self.free_start[d][1]),
                          "free_mb_lowest": mb(self.free_min[d][1])} for d in self.free_start],
                "disk_floor_mb": mb(self.floor)}

    # ---- stop signal --------------------------------------------------------------------------
    def catch_term(self):
        """SIGTERM ends the run as "stopped", with the report, instead of ending the process at once."""
        if threading.current_thread() is not threading.main_thread():
            return

        def on_term(signum, frame):
            first = self.tripped is None
            self.trip("stopped", "signal %d arrived" % signum)
            if first:
                raise ResourceEnded(None, *self.tripped)

        try:
            self._old_term = signal.signal(signal.SIGTERM, on_term)
        except (ValueError, OSError):
            self._old_term = None

    def release(self):
        if self._old_term is not None:
            try:
                signal.signal(signal.SIGTERM, self._old_term)
            except (ValueError, OSError):
                pass
            self._old_term = None


_guard = None


def start():
    global _guard
    _guard = Guard()
    return _guard


def stop():
    global _guard
    if _guard is not None:
        _guard.release()
    _guard = None


def check(phase=None, force=False):
    if _guard is not None:
        _guard.check(phase, force)


def trip(kind, detail):
    if _guard is not None:
        _guard.trip(kind, detail)


def diagnose(exc):
    """(kind, detail) when the exception means a resource ran out, else None."""
    if isinstance(exc, ResourceEnded):
        return exc.kind, exc.detail
    if isinstance(exc, MemoryError):
        return "memory", "Python could not get more memory (MemoryError)"
    if isinstance(exc, OSError):
        text = str(exc)
        if exc.errno in (errno.ENOSPC, errno.EDQUOT) or "No space left on device" in text or "Disk quota exceeded" in text:
            where = getattr(exc, "filename", None)
            return "disk", "a write failed for lack of space%s" % (" (%s)" % where if where else "")
        if exc.errno == errno.ENOMEM:
            return "memory", "the system refused more memory (%s)" % (exc.strerror or "ENOMEM")
    return None
