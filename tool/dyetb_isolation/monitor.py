"""In-process hooks for the isolation instrument.

One PEP 578 audit hook sees sockets, subprocesses, file opens, sqlite3 and
tempfile from anywhere in the process. Three small shims add what the audit
events do not give: time.sleep and asyncio.sleep (no audit event in 3.12),
and database drivers (to tell a socket database from other traffic, and to see
drivers whose sockets live in C code, such as libpq).

A test "leaves the process" when it reaches a database over a socket, a supplied
service, a non-loopback address or a loopback listener owned by another process,
starts another program, or uses a SQLite file outside temp (see LEAVING below).
"""
import asyncio
import contextvars
import functools
import importlib.abc
import importlib.util
import ipaddress
import os
import re
import socket
import sqlite3
import sys
import threading
import time

# ---- kinds recorded per test -------------------------------------------------
NET_EXTERNAL = "network_external"          # connect/sendto to a non-loopback address
LOOPBACK_OWN = "loopback_own"              # loopback to a listener this process owns
LOOPBACK_OTHER = "loopback_other"          # loopback to a listener another process owns
LOOPBACK_UNKNOWN = "loopback_owner_unknown"  # listener exists, owner not visible
LOOPBACK_NOLISTENER = "loopback_no_listener"  # nothing listening on that loopback port
SOCKET_DB = "socket_db"                    # database reached over a socket, any address
SUPPLIED = "supplied_service"              # a service the runner supplied, any address
INPROC_DB = "inproc_db"                    # sqlite :memory: or a sqlite file in temp
SQLITE_OUTSIDE = "sqlite_outside_tmp"      # sqlite file outside temp
PROGRAM = "program_started"                # another program started
WRITE_OUTSIDE = "write_outside_tmp"        # file write outside the temp directories
SLEEP_LONG = "sleep_long"                  # real sleep >= 50 ms

ALL_KINDS = (NET_EXTERNAL, LOOPBACK_OWN, LOOPBACK_OTHER, LOOPBACK_UNKNOWN,
             LOOPBACK_NOLISTENER, SOCKET_DB, SUPPLIED, INPROC_DB, SQLITE_OUTSIDE,
             PROGRAM, WRITE_OUTSIDE, SLEEP_LONG)
# Leaving the process. SQLite outside temp is included: block mode blocks it, and the
# block set equals the leaving set.
LEAVING = frozenset({SOCKET_DB, SUPPLIED, NET_EXTERNAL, LOOPBACK_OTHER, PROGRAM, SQLITE_OUTSIDE})
BLOCK_SET = LEAVING

SLEEP_THRESHOLD = 0.05
# Well-known database ports. Used only when no driver shim marked the call.
DB_PORTS = frozenset({5432, 3306, 1433, 1521, 27017, 6379, 9042, 5984, 11211, 9200, 26257})
UNIX_DB_PATTERNS = (".s.PGSQL.", "mysqld.sock", "mysql.sock", "redis.sock", "mongodb-")
MAX_EVENTS = 200


class BlockedError(ConnectionRefusedError):
    """Raised in block mode for network and socket-database access."""


class BlockedProgramError(PermissionError):
    """Raised in block mode when a test starts another program."""


class BlockedSQLiteError(sqlite3.OperationalError):
    """Raised in block mode for SQLite outside temp (or any SQLite with --dyetb-block-inproc-db)."""


class BlockedSleepError(RuntimeError):
    """Raised in the optional sleep-raise run for a real sleep >= 50 ms."""


_driver_ctx = contextvars.ContextVar("dyetb_db_driver", default=None)
MONITOR = None  # the active Monitor, if any


class Record:
    def __init__(self, nodeid):
        self.nodeid = nodeid
        self.counts = {}
        self.blocked = {}
        self.events = []
        self.sleep_seconds = 0.0          # measured wall time of sleeps >= 50 ms
        self.sleep_requested = 0.0
        self.short_sleeps = 0
        self.dns = set()
        self.forks = 0
        self.outside_host = False

    def add(self, kind, phase, blocked=False, **detail):
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if blocked:
            self.blocked[kind] = self.blocked.get(kind, 0) + 1
        if detail.get("loopback") is False:
            self.outside_host = True
        if len(self.events) < MAX_EVENTS:
            ev = {"kind": kind, "phase": phase, "blocked": blocked}
            ev.update(detail)
            self.events.append(ev)

    def to_dict(self):
        kinds = sorted(self.counts)
        return {
            "kinds": kinds,
            "counts": self.counts,
            "leaves_process": bool(LEAVING.intersection(kinds)),
            "leave_kinds": sorted(LEAVING.intersection(kinds)),
            "blocked": self.blocked,
            "sleep_long_count": self.counts.get(SLEEP_LONG, 0),
            "sleep_seconds": round(self.sleep_seconds, 4),
            "sleep_requested_seconds": round(self.sleep_requested, 4),
            "short_sleeps": self.short_sleeps,
            "loopback_owner_unknown": self.counts.get(LOOPBACK_UNKNOWN, 0),
            "loopback_no_listener": self.counts.get(LOOPBACK_NOLISTENER, 0),
            "contacted_outside_host": self.outside_host,
            "dns_lookups": sorted(self.dns),
            "forks": self.forks,
            "events": self.events,
        }


def _fspath(p):
    if isinstance(p, int) or p is None:
        return None
    try:
        p = os.fspath(p)
    except TypeError:
        return None
    if isinstance(p, bytes):
        p = os.fsdecode(p)
    return p


def _ip(host):
    try:
        return ipaddress.ip_address(str(host).split("%")[0])
    except ValueError:
        return None


def _is_local_ip(ip):
    if ip.is_loopback or ip.is_unspecified:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool(mapped and (mapped.is_loopback or mapped.is_unspecified))


def _hex_ip(h):
    b = bytes.fromhex(h)
    if len(b) == 4:
        return ipaddress.ip_address(b[::-1])
    return ipaddress.ip_address(b"".join(b[i:i + 4][::-1] for i in range(0, 16, 4)))


class Monitor:
    def __init__(self, mode="trace", sleep_raise=False, block_inproc_db=False, services=()):
        assert mode in ("trace", "block")
        self.mode = mode
        self.sleep_raise = sleep_raise
        self.block_kinds = set(BLOCK_SET) if mode == "block" else set()
        if mode == "block" and block_inproc_db:
            self.block_kinds.add(INPROC_DB)
        self.active = False
        self.current = None
        self.phase = None
        self.fixture_stack = []  # Records for shared (non-function) fixtures being set up
        self.outside = Record("<outside tests>")
        self.temp_dirs = []
        self.temp_files = set()
        self._tls = threading.local()
        self._own_ports = set()  # fallback when /proc is missing
        self.has_proc = os.path.exists("/proc/net/tcp")
        self.services = []  # (host, ips, port) or ("unix", path)
        with self.internal():
            for s in services:
                self._add_service(s)
        self._handlers = {
            "socket.connect": self._on_connect,
            "socket.sendto": self._on_sendto,
            "socket.sendmsg": self._on_sendto,
            "socket.bind": self._on_bind,
            "socket.getaddrinfo": self._on_getaddrinfo,
            "subprocess.Popen": lambda a: self._on_program("subprocess.Popen", a[1] if a[1] is not None else a[0]),
            "os.system": lambda a: self._on_program("os.system", a[0]),
            "os.exec": lambda a: self._on_program("os.exec", a[1]),
            "os.posix_spawn": lambda a: self._on_program("os.posix_spawn", a[1]),
            "os.fork": self._on_fork,
            "open": self._on_open,
            "os.remove": lambda a: self._on_path_change("os.remove", a[0], a[1]),
            "os.rmdir": lambda a: self._on_path_change("os.rmdir", a[0], a[1]),
            "os.mkdir": lambda a: self._on_path_change("os.mkdir", a[0], a[2]),
            "os.rename": self._on_rename,
            "os.truncate": lambda a: self._on_path_change("os.truncate", a[0], None),
            "os.symlink": lambda a: self._on_path_change("os.symlink", a[1], a[2]),
            "os.link": lambda a: self._on_path_change("os.link", a[1], a[3]),
            "shutil.rmtree": lambda a: self._on_path_change("shutil.rmtree", a[0], a[1]),
            "tempfile.mkdtemp": lambda a: self.add_temp_dir(a[0]),
            "tempfile.mkstemp": lambda a: self.temp_files.add(os.path.realpath(_fspath(a[0]))),
            "sqlite3.connect": self._on_sqlite,
        }

    # ---- lifecycle -------------------------------------------------------
    def install(self):
        global MONITOR
        MONITOR = self
        _install_shims()
        sys.addaudithook(_audit)
        self.active = True

    def uninstall(self):
        global MONITOR
        self.active = False
        MONITOR = None

    def begin(self, nodeid):
        self.current = Record(nodeid)
        return self.current

    def end(self):
        rec, self.current, self.phase = self.current, None, None
        return rec

    def push_fixture(self, name):
        """Events until pop_fixture go to a shared fixture's own record, counted for every test that depends on it."""
        rec = Record("fixture:" + name)
        self.fixture_stack.append(rec)
        return rec

    def pop_fixture(self, rec):
        if self.fixture_stack and self.fixture_stack[-1] is rec:
            self.fixture_stack.pop()
        elif rec in self.fixture_stack:
            self.fixture_stack.remove(rec)

    def add_temp_dir(self, path):
        p = _fspath(path)
        if p:
            self.temp_dirs.append(os.path.realpath(p))

    class _Internal:
        def __init__(self, tls):
            self.tls = tls

        def __enter__(self):
            self.prev = getattr(self.tls, "busy", False)
            self.tls.busy = True

        def __exit__(self, *exc):
            self.tls.busy = self.prev

    def internal(self):
        """Context manager: events inside are not recorded (instrument's own work)."""
        return Monitor._Internal(self._tls)

    # ---- dispatch --------------------------------------------------------
    def dispatch(self, event, args):
        h = self._handlers.get(event)
        if h is None or not self.active or getattr(self._tls, "busy", False):
            return
        self._tls.busy = True
        try:
            h(args)
        finally:
            self._tls.busy = False

    def _rec(self):
        if self.fixture_stack:
            return self.fixture_stack[-1]
        return self.current if self.current is not None else self.outside

    def _emit(self, kind, error_cls, **detail):
        rec = self._rec()
        block = kind in self.block_kinds and self.current is not None
        rec.add(kind, self.phase, blocked=block, **detail)
        if block:
            raise error_cls("dyetb isolation block mode: %s %s" % (kind, detail.get("target", "")))

    # ---- network ---------------------------------------------------------
    def _add_service(self, spec):
        if spec.startswith("unix:"):
            self.services.append(("unix", os.path.realpath(spec[5:]), None))
            return
        host, _, port = spec.rpartition(":")
        ips = set()
        try:
            for info in socket.getaddrinfo(host, int(port)):
                ips.add(str(_ip(info[4][0])))
        except OSError:
            pass
        self.services.append((host, ips, int(port)))

    def _is_supplied(self, host, ips, port):
        for h, sips, sport in self.services:
            if h == "unix":
                continue
            if sport == port and (h == host or sips.intersection(str(i) for i in ips)):
                return True
        return False

    def _on_bind(self, a):
        sock, addr = a[0], a[1]
        if isinstance(addr, tuple) and len(addr) >= 2:
            self._own_ports.add(addr[1])

    def _on_getaddrinfo(self, a):
        host = a[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        if isinstance(host, str) and host and _ip(host) is None and host not in ("localhost", "localhost.localdomain"):
            self._rec().dns.add(host)

    def _on_connect(self, a):
        self._on_socket(a[0], a[1], "connect")

    def _on_sendto(self, a):
        if len(a) > 1 and a[1] is not None:
            self._on_socket(a[0], a[1], "sendto")

    def _on_socket(self, sock, address, how):
        try:
            fam = sock.family
        except Exception:
            return
        if fam == getattr(socket, "AF_UNIX", None):
            self._on_unix(address, how)
        elif fam in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
            self._on_inet(sock, address, how)

    def _resolve(self, host, port, socktype):
        ip = _ip(host)
        if ip is not None:
            return [ip]
        try:
            return [_ip(i[4][0]) for i in socket.getaddrinfo(host, port, type=socktype)]
        except (OSError, UnicodeError):
            return []

    def _on_inet(self, sock, address, how):
        host, port = address[0], address[1]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        proto = "udp" if sock.type == socket.SOCK_DGRAM else "tcp"
        ips = [i for i in self._resolve(host, port, sock.type) if i is not None]
        loopback = bool(ips) and all(_is_local_ip(i) for i in ips)
        detail = {"target": "%s:%s" % (host, port), "ip": str(ips[0]) if ips else None,
                  "proto": proto, "how": how, "loopback": loopback}
        driver = _driver_ctx.get()
        if driver:
            detail["driver"] = driver
        if loopback:
            owner, pid = self._inet_owner(proto, port, ips)
            detail["owner"] = owner
            if pid:
                detail["owner_pid"] = pid
            if owner == "own":
                kind = LOOPBACK_OWN
            elif self._is_supplied(host, ips, port):
                kind = SUPPLIED
            elif driver or port in DB_PORTS:
                kind = SOCKET_DB
            elif owner == "other":
                kind = LOOPBACK_OTHER
            elif owner == "unknown":
                kind = LOOPBACK_UNKNOWN
            else:
                kind = LOOPBACK_NOLISTENER
        elif self._is_supplied(host, ips, port):
            kind = SUPPLIED
        elif driver or port in DB_PORTS:
            kind = SOCKET_DB
        else:
            kind = NET_EXTERNAL
        self._emit(kind, BlockedError, **detail)

    def _on_unix(self, address, how):
        if isinstance(address, bytes):
            path = ("@" + address[1:].decode("utf-8", "replace")) if address[:1] == b"\0" else os.fsdecode(address)
        elif isinstance(address, str):
            path = ("@" + address[1:]) if address[:1] == "\0" else address
        else:
            return
        owner, pid = self._unix_owner(path)
        detail = {"target": "unix:" + path, "how": how, "owner": owner, "proto": "unix", "loopback": True}
        if pid:
            detail["owner_pid"] = pid
        driver = _driver_ctx.get()
        rp = os.path.realpath(path) if not path.startswith("@") else path
        if owner == "own":
            kind = LOOPBACK_OWN
        elif any(h == "unix" and p == rp for h, p, _ in self.services):
            kind = SUPPLIED
        elif driver or any(s in path for s in UNIX_DB_PATTERNS):
            kind = SOCKET_DB
        elif owner == "other":
            kind = LOOPBACK_OTHER
        elif owner == "unknown":
            kind = LOOPBACK_UNKNOWN
        else:
            kind = LOOPBACK_NOLISTENER
        self._emit(kind, BlockedError, **detail)

    # ---- listener ownership via /proc ------------------------------------
    def _inet_owner(self, proto, port, ips):
        if not self.has_proc:
            return ("own", None) if port in self._own_ports else ("unknown", None)
        files = ("/proc/net/tcp", "/proc/net/tcp6") if proto == "tcp" else ("/proc/net/udp", "/proc/net/udp6")
        state = "0A" if proto == "tcp" else "07"
        inodes = set()
        for f in files:
            try:
                with open(f) as fh:
                    lines = fh.read().splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                parts = line.split()
                if len(parts) < 10 or parts[3] != state:
                    continue
                lip, lport = parts[1].split(":")
                if int(lport, 16) != port:
                    continue
                ip = _hex_ip(lip)
                if _is_local_ip(ip) or ip in ips:
                    inodes.add(parts[9])
        return self._owner_of(inodes)

    def _unix_owner(self, path):
        if not self.has_proc:
            return "unknown", None
        inodes = set()
        try:
            with open("/proc/net/unix") as fh:
                lines = fh.read().splitlines()[1:]
        except OSError:
            return "unknown", None
        for line in lines:
            parts = line.split()
            if len(parts) >= 8 and parts[7] == path and int(parts[3], 16) & 0x10000:
                inodes.add(parts[6])
        return self._owner_of(inodes)

    @staticmethod
    def _fd_match(fd_dir, targets):
        for fd in os.listdir(fd_dir):
            try:
                if os.readlink(os.path.join(fd_dir, fd)) in targets:
                    return True
            except OSError:
                continue
        return False

    def _owner_of(self, inodes):
        inodes.discard("0")
        if not inodes:
            return "none", None
        targets = {"socket:[%s]" % i for i in inodes}
        if self._fd_match("/proc/self/fd", targets):
            return "own", None
        me = str(os.getpid())
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or pid == me:
                continue
            try:
                if self._fd_match("/proc/%s/fd" % pid, targets):
                    return "other", int(pid)
            except OSError:
                continue
        return "unknown", None

    # ---- programs ----------------------------------------------------------
    def _on_program(self, how, argv):
        if isinstance(argv, (list, tuple)):
            argv = [os.fsdecode(x) if isinstance(x, bytes) else str(x) for x in argv[:6]]
        elif isinstance(argv, bytes):
            argv = os.fsdecode(argv)
        else:
            argv = str(argv)
        self._emit(PROGRAM, BlockedProgramError, how=how, target=str(argv)[:200])

    def _on_fork(self, a):
        self._rec().forks += 1

    # ---- files -------------------------------------------------------------
    def in_temp(self, path):
        p = _fspath(path)
        if p is None:
            return True
        rp = os.path.realpath(p)
        if rp.startswith("/dev/") or rp.startswith("/proc/"):
            return True
        if "__pycache__" in rp and ".pyc" in rp:
            return True  # bytecode cache (also set PYTHONDONTWRITEBYTECODE=1)
        if rp in self.temp_files:
            return True
        for d in self.temp_dirs:
            if rp == d or rp.startswith(d + os.sep):
                return True
        return False

    def _on_open(self, a):
        path, mode, flags = a[0], a[1], a[2]
        if isinstance(path, int):
            return
        if isinstance(mode, str):
            write = any(c in mode for c in "wax+")
        else:
            write = bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        if not write:
            return
        p = _fspath(path)
        if p and os.path.isdir(p):
            # Opening a directory for writing only works with O_TMPFILE: an anonymous
            # file with no name, gone on close (tempfile.TemporaryFile on Linux).
            # Count it as temp when the directory is the system temp dir or a temp dir.
            import tempfile
            if os.path.realpath(p) == os.path.realpath(tempfile.gettempdir()) or self.in_temp(p):
                return
        if not self.in_temp(path):
            self._rec().add(WRITE_OUTSIDE, self.phase, how="open", target=_fspath(path))

    def _on_path_change(self, how, path, dir_fd):
        if dir_fd not in (None, -1):
            return  # relative to a directory fd (shutil.rmtree internals); root was checked
        if not self.in_temp(path):
            self._rec().add(WRITE_OUTSIDE, self.phase, how=how, target=_fspath(path))

    def _on_rename(self, a):
        src, dst = a[0], a[1]
        for p in (src, dst):
            if not self.in_temp(p):
                self._rec().add(WRITE_OUTSIDE, self.phase, how="os.rename", target=_fspath(p))
                return

    # ---- sqlite ------------------------------------------------------------
    def _on_sqlite(self, a):
        db = _fspath(a[0]) if not isinstance(a[0], str) else a[0]
        if db is None:
            return
        memory = False
        path = db
        if db in ("", ":memory:"):
            memory = True
        elif db.startswith("file:"):
            rest, _, query = db[5:].partition("?")
            if rest.startswith("//"):
                rest = rest[2:]
            if rest in ("", ":memory:") or re.search(r"(^|&)mode=memory(&|$)", query):
                memory = True
            path = rest
        if memory:
            self._emit(INPROC_DB, BlockedSQLiteError, mode="memory", target=db)
        elif self.in_temp(path):
            self._emit(INPROC_DB, BlockedSQLiteError, mode="temp-file", target=db)
        else:
            self._emit(SQLITE_OUTSIDE, BlockedSQLiteError, target=db)

    # ---- sleep -------------------------------------------------------------
    def sleep_start(self, secs, how):
        """Called before a real sleep. Returns a token for sleep_end, or None."""
        if not self.active or getattr(self._tls, "busy", False):
            return None
        try:
            secs = float(secs)
        except (TypeError, ValueError):
            return None
        rec = self._rec()
        if secs < SLEEP_THRESHOLD:
            rec.short_sleeps += 1
            return None
        block = self.mode == "block" and self.sleep_raise and self.current is not None
        rec.add(SLEEP_LONG, self.phase, blocked=block, how=how, seconds=secs)
        if block:
            raise BlockedSleepError("dyetb isolation sleep-raise run: %s(%s)" % (how, secs))
        rec.sleep_requested += secs
        return (rec, time.perf_counter())

    @staticmethod
    def sleep_end(token):
        if token:
            rec, t0 = token
            rec.sleep_seconds += time.perf_counter() - t0

    # ---- native db drivers -------------------------------------------------
    def on_native_db(self, driver, args, kwargs):
        if not self.active or getattr(self._tls, "busy", False):
            return
        self._tls.busy = True
        try:
            host = kwargs.get("host")
            dsn = args[0] if args and isinstance(args[0], str) else kwargs.get("dsn") or kwargs.get("conninfo")
            if host is None and isinstance(dsn, str):
                m = re.search(r"(?:^|\s)host=(\S+)", dsn) or re.search(r"@([^/:?]+)", dsn)
                host = m.group(1) if m else None
            loopback = None
            if isinstance(host, str) and host:
                if host.startswith("/"):
                    loopback = True
                else:
                    ips = [i for i in self._resolve(host, 0, socket.SOCK_STREAM) if i is not None]
                    loopback = (all(_is_local_ip(i) for i in ips) if ips else False)
            self._emit(SOCKET_DB, BlockedError, driver=driver, how="driver-shim",
                       target=str(host), loopback=loopback)
        finally:
            self._tls.busy = False


def _audit(event, args):
    m = MONITOR
    if m is not None:
        m.dispatch(event, args)


# ---- shims ------------------------------------------------------------------
_orig_time_sleep = time.sleep
_orig_async_sleep = asyncio.sleep


def _time_sleep(secs):
    m = MONITOR
    tok = m.sleep_start(secs, "time.sleep") if m is not None else None
    try:
        return _orig_time_sleep(secs)
    finally:
        Monitor.sleep_end(tok)


async def _async_sleep(delay, result=None):
    m = MONITOR
    tok = m.sleep_start(delay, "asyncio.sleep") if m is not None else None
    try:
        return await _orig_async_sleep(delay, result)
    finally:
        Monitor.sleep_end(tok)


def _ctx_wrap(fn, name):
    @functools.wraps(fn)
    def wrapper(*a, **k):
        tok = _driver_ctx.set(name)
        try:
            return fn(*a, **k)
        finally:
            _driver_ctx.reset(tok)
    wrapper.__dyetb_shim__ = True
    return wrapper


def _native_wrap(fn, name):
    @functools.wraps(fn)
    def wrapper(*a, **k):
        m = MONITOR
        if m is not None:
            m.on_native_db(name, a[1:] if a and isinstance(a[0], type) else a, k)
        return fn(*a, **k)
    wrapper.__dyetb_shim__ = True
    return wrapper


def _patch_attr(owner, attr, wrap, name, classmeth=False):
    fn = owner.__dict__.get(attr) if isinstance(owner, type) else getattr(owner, attr, None)
    if fn is None:
        return
    if classmeth:
        inner = fn.__func__ if isinstance(fn, classmethod) else None
        if inner is None or getattr(inner, "__dyetb_shim__", False):
            return
        setattr(owner, attr, classmethod(wrap(inner, name)))
        return
    if getattr(fn, "__dyetb_shim__", False):
        return
    setattr(owner, attr, wrap(fn, name))


def _patch_redis(m):
    cls = getattr(m, "AbstractConnection", None) or getattr(m, "Connection", None)
    if cls is not None:
        _patch_attr(cls, "connect", _ctx_wrap, "redis")


def _patch_pymysql(m):
    if hasattr(m, "Connection"):
        _patch_attr(m.Connection, "connect", _ctx_wrap, "pymysql")


def _patch_psycopg(m):
    for cname in ("Connection", "AsyncConnection"):
        cls = getattr(m, cname, None)
        if cls is not None:
            for klass in cls.__mro__:
                if "connect" in klass.__dict__:
                    _patch_attr(klass, "connect", _native_wrap, "psycopg", classmeth=True)
                    break


DRIVER_PATCHES = {
    # Python-level drivers: mark their socket connects as database connects.
    "redis.connection": _patch_redis,
    "pymysql.connections": _patch_pymysql,
    # Drivers whose sockets live in C (libpq, libmysqlclient): record at the call.
    "psycopg2": lambda m: _patch_attr(m, "connect", _native_wrap, "psycopg2"),
    "psycopg": _patch_psycopg,
    "MySQLdb": lambda m: _patch_attr(m, "connect", _native_wrap, "MySQLdb"),
}


class _PatchFinder(importlib.abc.MetaPathFinder):
    _busy = set()

    def find_spec(self, name, path, target=None):
        if name not in DRIVER_PATCHES or name in self._busy:
            return None
        self._busy.add(name)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            self._busy.discard(name)
        if spec is None or spec.loader is None or not hasattr(spec.loader, "exec_module"):
            return spec
        orig = spec.loader.exec_module

        def exec_module(module, _orig=orig, _name=name):
            _orig(module)
            DRIVER_PATCHES[_name](module)
        spec.loader.exec_module = exec_module
        return spec


_shims_installed = False


def _install_shims():
    global _shims_installed
    if _shims_installed:
        return
    _shims_installed = True
    time.sleep = _time_sleep
    asyncio.sleep = _async_sleep
    asyncio.tasks.sleep = _async_sleep
    for name, patch in DRIVER_PATCHES.items():
        if name in sys.modules:
            patch(sys.modules[name])
    sys.meta_path.insert(0, _PatchFinder())
