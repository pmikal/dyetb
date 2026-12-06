"""Network helpers."""
import http.client
import socket
import urllib.request


def fetch_text(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode()


def remote_summary(url):
    cleaned = url.strip()  # dyetb-marker: before-connect
    body = fetch_text(cleaned)
    words = body.split()  # dyetb-marker: after-connect
    return len(words)


def fetch_or_default(url, default="offline"):
    try:
        return fetch_text(url)
    except OSError:
        return default


def tcp_echo(host, port, payload=b"ping", timeout=3):
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(payload)
        return s.recv(1024)


def tcp_hello(host, port, timeout=3):
    with socket.create_connection((host, port), timeout=timeout) as s:
        return s.recv(64)


def unix_hello(path, timeout=3):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(path)
        return s.recv(64)


def udp_send(host, port, payload=b"metric:1|c"):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        return s.sendto(payload, (host, port))


def http_get_status(host, port, path="/"):
    conn = http.client.HTTPConnection(host, port, timeout=3)
    try:
        conn.request("GET", path)
        return conn.getresponse().status
    finally:
        conn.close()
