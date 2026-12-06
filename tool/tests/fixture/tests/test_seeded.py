"""Seeded bad tests: one or more of every recorded kind. Expected flags are in manifest.json."""
import os
import sqlite3
import threading

import pytest

from conftest import run_index
from fixture_app import files, net, proc, store, timing

OUTSIDE_TMP_FILE = "/tmp/dyetb-fixture-outside.txt"   # system /tmp, but not a test temp dir


# ---- network, non-loopback -------------------------------------------------
def test_external_http(peer):
    assert net.remote_summary("http://%s:8000/" % peer) > 3


def test_external_http_error_swallowed(peer):
    # Leaves the process, but survives block mode because the code falls back.
    assert isinstance(net.fetch_or_default("http://%s:8000/" % peer), str)


def test_external_from_background_thread(peer):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("v", net.fetch_text("http://%s:8000/" % peer)))
    t.start()
    t.join(5)
    assert "hello" in out["v"]


def test_external_udp(peer):
    assert net.udp_send(peer, 9999) > 0


# ---- loopback to another process --------------------------------------------
def test_loopback_listener_other_process():
    assert net.http_get_status("127.0.0.1", 18080) == 200


def test_unix_socket_other_process():
    assert net.unix_hello("/tmp/dyetb-fixture-other.sock") == b"hi"


def test_loopback_owner_not_visible():
    # Listener runs as root; pytest runs as another user and cannot see its fds.
    assert net.http_get_status("127.0.0.1", 18090) == 200


# ---- socket databases ----------------------------------------------------------
def test_socket_db_redis_driver(peer):
    assert store.redis_ping(peer, 16379) is True


def test_socket_db_native_driver_psycopg2(peer):
    import psycopg2
    with pytest.raises(psycopg2.OperationalError):
        store.pg_connect(peer, 15432)


def test_socket_db_port_on_loopback():
    assert net.tcp_hello("127.0.0.1", 5432) == b"N"


# ---- supplied service (runner passes --service dyetb-peer:19000) ---------------
def test_supplied_service(peer):
    assert net.tcp_echo(peer, 19000) == b"ping"


# ---- other programs -------------------------------------------------------------
def test_subprocess_run():
    assert proc.python_version_via_subprocess() == "3"


def test_os_system():
    assert proc.shell_true() == 0


def test_subprocess_server_on_loopback():
    p, port = proc.start_child_server()
    try:
        assert net.http_get_status("127.0.0.1", port) in (200, 404)
    finally:
        p.wait(5)


def test_program_in_fixture_setup(python_version_in_setup):
    assert python_version_in_setup.startswith("Python")


# ---- file writes outside temp ---------------------------------------------------
def test_write_outside_tmp_system_tmp():
    assert files.write_report(OUTSIDE_TMP_FILE, "x") == 1
    os.remove(OUTSIDE_TMP_FILE)


def test_write_outside_tmp_in_cwd():
    path = os.path.join(os.getcwd(), "fixture-output.bin")
    assert files.write_report_osopen(path) == 1
    os.remove(path)


# ---- sqlite outside temp ----------------------------------------------------------
def test_sqlite_file_outside_tmp():
    path = os.path.join(os.getcwd(), "fixture-outside.db")
    try:
        s = store.Store(path)
        s.put("a", "b")
        assert s.get("a") == "b"
        s.close()
    finally:
        if os.path.exists(path):
            os.remove(path)


# ---- real sleeps >= 50 ms -------------------------------------------------------------
def test_sleep_200ms():
    assert timing.wait(0.2) == 0.2


def test_sleep_exactly_50ms():
    assert timing.wait(0.05) == 0.05


def test_sleep_from_import():
    assert timing.wait_imported(0.06) == 0.06


def test_asyncio_sleep_100ms():
    assert timing.wait_async(0.1) == 0.1


# ---- flaky: the 2-of-3 rule -------------------------------------------------------------
def test_flaky_fails_first_run_only():
    assert run_index() != 1


def test_flaky_external_passes_first_run_only(peer):
    body = net.fetch_text("http://%s:8000/" % peer)
    assert body and run_index() == 1
