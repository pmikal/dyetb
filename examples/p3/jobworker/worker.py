"""Worker that pulls jobs from a JobStore, runs handlers, retries with backoff."""
import logging
import threading
import traceback
from typing import Any, Callable, Dict, List, Optional

from .store import Job, JobStore

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, store: JobStore, base_delay: float = 1.0, max_delay: float = 300.0,
                 poll_interval: float = 0.5):
        self.store = store
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.poll_interval = poll_interval
        self.handlers: Dict[str, Callable[[Any], Any]] = {}
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []

    def register(self, name: str, fn: Optional[Callable] = None):
        """Register a handler; usable as `worker.register("n", fn)` or as a decorator."""
        if fn is None:
            def deco(f):
                self.handlers[name] = f
                return f
            return deco
        self.handlers[name] = fn
        return fn

    def backoff(self, attempts: int) -> float:
        """Delay before the next try, after `attempts` failed attempts (exponential)."""
        return min(self.base_delay * 2 ** (attempts - 1), self.max_delay)

    def run_once(self) -> Optional[Job]:
        """Process at most one due job. Returns the job's updated state, or None if idle."""
        job = self.store.claim()
        if job is None:
            return None
        try:
            handler = self.handlers.get(job.name)
            if handler is None:
                raise LookupError(f"no handler registered for {job.name!r}")
            result = handler(job.payload)
            self.store.mark_succeeded(job.id, result)
        except Exception as exc:  # handler errors must never kill the worker
            err = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            if job.attempts < job.max_attempts:
                delay = self.backoff(job.attempts)
                log.warning("job %s failed (attempt %d/%d), retry in %.1fs: %s",
                            job.id, job.attempts, job.max_attempts, delay, err)
                self.store.mark_retry(job.id, err, self.store.clock() + delay)
            else:
                log.error("job %s permanently failed: %s", job.id, err)
                self.store.mark_failed(job.id, err)
        return self.store.get(job.id)

    def drain(self) -> int:
        """Process all currently due jobs; returns how many runs were executed."""
        n = 0
        while self.run_once() is not None:
            n += 1
        return n

    def _loop(self):
        while not self._stop.is_set():
            try:
                if self.run_once() is None:
                    self._stop.wait(self.poll_interval)
            except Exception:
                log.exception("worker loop error")
                self._stop.wait(self.poll_interval)

    def start(self, concurrency: int = 1):
        self._stop.clear()
        for i in range(concurrency):
            t = threading.Thread(target=self._loop, name=f"worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: Optional[float] = None):
        """Stop gracefully: in-flight jobs finish, no new ones are claimed."""
        self._stop.set()
        for t in self._threads:
            t.join(timeout)
        self._threads.clear()
