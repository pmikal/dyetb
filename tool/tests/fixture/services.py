"""Peers the seeded fixture tests talk to. Not collected by pytest.

  python services.py peer        # in the peer container (non-loopback host "dyetb-peer")
  python services.py local       # in the test container, as the same user as pytest
  python services.py local-root  # in the test container, as root (its user not visible to pytest)
"""
import http.server
import os
import socket
import socketserver
import sys
import threading


class Quiet(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        body = b"hello from a listener in another process\n"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class TS(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def http_server(host, port):
    srv = TS((host, port), Quiet)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def tcp_server(host, port, handler):
    class H(socketserver.BaseRequestHandler):
        def handle(self):
            handler(self.request)
    srv = TS((host, port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def echo(conn):
    data = conn.recv(1024)
    conn.sendall(data)


def hello(conn):
    conn.sendall(b"N")  # what a postgres server says to an SSL request: "no"


def close_now(conn):
    conn.close()


def fake_redis(conn):
    """Answers +PONG to PING and +OK to anything else (enough for redis-py's ping)."""
    buf = b""
    while True:
        data = conn.recv(4096)
        if not data:
            return
        buf += data
        while True:
            cmd, buf = _resp_command(buf)
            if cmd is None:
                break
            conn.sendall(b"+PONG\r\n" if cmd and cmd[0].upper() == b"PING" else b"+OK\r\n")


def _resp_command(buf):
    if not buf.startswith(b"*"):
        return None, buf
    try:
        head, rest = buf.split(b"\r\n", 1)
        n = int(head[1:])
        parts = []
        for _ in range(n):
            ln, rest = rest.split(b"\r\n", 1)
            size = int(ln[1:])
            if len(rest) < size + 2:
                return None, buf
            parts.append(rest[:size])
            rest = rest[size + 2:]
        return parts, rest
    except ValueError:
        return None, buf


def udp_sink(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((host, port))

    def loop():
        while True:
            s.recvfrom(4096)
    threading.Thread(target=loop, daemon=True).start()


def unix_server(path):
    if os.path.exists(path):
        os.unlink(path)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    os.chmod(path, 0o777)
    s.listen(8)

    def loop():
        while True:
            c, _ = s.accept()
            c.sendall(b"hi")
            c.close()
    threading.Thread(target=loop, daemon=True).start()


def main(which):
    if which == "peer":
        http_server("0.0.0.0", 8000)
        tcp_server("0.0.0.0", 16379, fake_redis)   # non-standard port: driver shim must find it
        tcp_server("0.0.0.0", 15432, close_now)    # non-standard port: psycopg2 shim must find it
        tcp_server("0.0.0.0", 19000, echo)         # the "supplied service"
        udp_sink("0.0.0.0", 9999)
    elif which == "local":
        http_server("127.0.0.1", 18080)
        tcp_server("127.0.0.1", 5432, hello)       # standard postgres port, no driver
        unix_server("/tmp/dyetb-fixture-other.sock")
    elif which == "local-root":
        http_server("127.0.0.1", 18090)
    else:
        raise SystemExit("unknown: " + which)
    print("services up: " + which, flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main(sys.argv[1])
