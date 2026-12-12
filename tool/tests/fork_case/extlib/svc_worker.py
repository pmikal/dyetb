"""Stand-in third-party library: starts a worker thread at import time (like a client library
with a background event loop). Threads do not survive fork(), so a fork-server child that
imports this module has no worker thread and ask() times out."""
import queue
import threading

_requests = queue.Queue()


def _serve():
    while True:
        x, reply = _requests.get()
        reply.put(x * 2)


_thread = threading.Thread(target=_serve, daemon=True, name="svc-worker")
_thread.start()


def ask(x, timeout=1.0):
    reply = queue.Queue(maxsize=1)
    _requests.put((x, reply))
    try:
        return reply.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError("worker thread not running") from None
