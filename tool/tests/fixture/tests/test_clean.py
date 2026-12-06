"""Clean tests: nothing here leaves the process. Allowed recorded kinds are listed in the manifest."""
import asyncio
import http.server
import os
import socket
import sqlite3
import tempfile
import threading
from unittest import mock

import pytest

from fixture_app import core, files, net, store, timing


def test_add():
    assert core.add(2, 3) == 5


@pytest.mark.parametrize("text,slug", [("A b", "a-b"), ("x", "x"), ("Hello  World", "hello-world")])
def test_slugify(text, slug):
    assert core.slugify(text) == slug


@pytest.mark.smoke
def test_parse_kv_unrelated_marker():
    assert core.parse_kv("a = 1") == ("a", "1")


def test_write_in_tmp_path(tmp_path):
    assert files.write_report(tmp_path / "r.txt", "hi") == 2
    assert files.write_report_osopen(str(tmp_path / "r.bin")) == 1
    os.remove(tmp_path / "r.txt")


def test_write_in_tempfile_dir():
    with tempfile.TemporaryDirectory() as d:
        assert files.write_report(os.path.join(d, "r.txt"), "abc") == 3


def test_write_named_tempfile():
    with tempfile.NamedTemporaryFile("w") as fh:
        fh.write("x")


def test_write_anonymous_tempfile():
    with tempfile.TemporaryFile() as fh:
        fh.write(b"x")


def test_write_dev_null():
    with open(os.devnull, "w") as fh:
        fh.write("discarded")


def test_read_outside_tmp():
    with open(os.path.abspath(__file__)) as fh:
        assert "Clean tests" in fh.read()


def test_sqlite_memory():
    s = store.Store(":memory:")
    s.put("a", "1")
    assert s.get("a") == "1"


def test_sqlite_memory_uri():
    db = sqlite3.connect("file:fixture?mode=memory&cache=shared", uri=True)
    assert db.execute("select 1").fetchone() == (1,)


def test_sqlite_file_in_tmp_path(tmp_path):
    s = store.Store(str(tmp_path / "app.db"))
    s.put("k", "v")
    assert s.get("k") == "v"


def test_sqlite_file_in_tempfile_dir():
    d = tempfile.mkdtemp()
    s = store.Store(os.path.join(d, "app.db"))
    s.put("k", "v")
    s.close()


def test_own_http_server_on_loopback():
    srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    try:
        assert net.http_get_status("127.0.0.1", srv.server_address[1], "/") in (200, 404)
    finally:
        t.join(3)
        srv.server_close()


def test_own_unix_socket_server(tmp_path):
    path = str(tmp_path / "own.sock")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    s.listen(1)

    def serve():
        c, _ = s.accept()
        c.sendall(b"hi")
        c.close()
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    assert net.unix_hello(path) == b"hi"
    t.join(3)
    s.close()


def test_socketpair_in_process():
    a, b = socket.socketpair()
    a.sendall(b"x")
    assert b.recv(1) == b"x"
    a.close()
    b.close()


def test_asyncio_event_loop_only():
    async def go():
        await asyncio.sleep(0)
        return 1
    assert asyncio.run(go()) == 1


def test_short_sleep():
    assert timing.wait(0.01) == 0.01


def test_sleep_just_under_threshold():
    assert timing.wait(0.049) == 0.049


def test_mocked_sleep():
    with mock.patch("time.sleep") as fake:
        assert timing.wait(5) == 5
    fake.assert_called_once_with(5)


def test_mocked_network():
    with mock.patch("urllib.request.urlopen") as fake:
        fake.return_value.__enter__.return_value.read.return_value = b"a b c"
        assert net.fetch_text("http://example.invalid/") == "a b c"


def test_loopback_nothing_listening():
    with pytest.raises(ConnectionRefusedError):
        net.tcp_hello("127.0.0.1", 1)
