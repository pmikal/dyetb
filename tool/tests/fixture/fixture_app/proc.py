"""Starting other programs."""
import os
import subprocess
import sys


def python_version_via_subprocess():
    out = subprocess.run([sys.executable, "-c", "import sys; print(sys.version_info[0])"],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def shell_true():
    return os.system("true")


SERVER = r"""
import http.server, sys
srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
print(srv.server_address[1], flush=True)
srv.handle_request()
"""


def start_child_server():
    p = subprocess.Popen([sys.executable, "-c", SERVER], stdout=subprocess.PIPE, text=True)
    port = int(p.stdout.readline())
    return p, port
