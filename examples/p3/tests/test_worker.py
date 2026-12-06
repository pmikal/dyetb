import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jobworker import JobStore, Worker  # noqa: E402


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.store = JobStore(clock=self.clock)
        self.w = Worker(self.store, base_delay=2, max_delay=10, poll_interval=0.01)

    def test_success_records_result(self):
        self.w.register("add", lambda p: p["a"] + p["b"])
        jid = self.store.enqueue("add", {"a": 1, "b": 2})
        job = self.w.run_once()
        self.assertEqual((job.status, job.result, job.attempts), ("succeeded", 3, 1))
        self.assertIsNotNone(job.finished_at)
        self.assertEqual(self.store.get(jid).result, 3)

    def test_idle_returns_none(self):
        self.assertIsNone(self.w.run_once())

    def test_retry_then_success(self):
        calls = []

        def flaky(p):
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("boom")
            return "ok"

        self.w.register("flaky", flaky)
        self.store.enqueue("flaky", max_attempts=3)
        j = self.w.run_once()
        self.assertEqual(j.status, "pending")
        self.assertIn("boom", j.error)
        self.assertIsNone(self.w.run_once())  # backoff not elapsed
        self.clock.t += 2
        self.assertEqual(self.w.run_once().status, "pending")
        self.clock.t += 4  # exponential: 2s then 4s
        j = self.w.run_once()
        self.assertEqual((j.status, j.result, j.attempts, j.error), ("succeeded", "ok", 3, None))

    def test_exhausted_retries_fail(self):
        def bad(p):
            raise ValueError("nope")

        self.w.register("bad", bad)
        self.store.enqueue("bad", max_attempts=2)
        self.w.run_once()
        self.clock.t += 100
        j = self.w.run_once()
        self.assertEqual((j.status, j.attempts), ("failed", 2))
        self.assertIn("ValueError: nope", j.error)
        self.clock.t += 1000
        self.assertIsNone(self.w.run_once())

    def test_unknown_handler_fails_job(self):
        self.store.enqueue("missing", max_attempts=1)
        j = self.w.run_once()
        self.assertEqual(j.status, "failed")
        self.assertIn("no handler", j.error)

    def test_backoff_capped(self):
        self.assertEqual([self.w.backoff(n) for n in (1, 2, 3, 4, 5)], [2, 4, 8, 10, 10])

    def test_delay_and_ordering(self):
        order = []
        self.w.register("t", order.append)
        self.store.enqueue("t", "late", delay=5)
        self.store.enqueue("t", "first")
        self.store.enqueue("t", "second")
        self.assertEqual(self.w.drain(), 2)
        self.clock.t += 5
        self.w.drain()
        self.assertEqual(order, ["first", "second", "late"])

    def test_requeue_stale(self):
        self.store.enqueue("t")
        self.assertIsNotNone(self.store.claim())  # worker "crashes" here
        self.assertEqual(self.store.requeue_stale(60), 0)
        self.clock.t += 61
        self.assertEqual(self.store.requeue_stale(60), 1)
        self.assertEqual(self.store.counts(), {"pending": 1})

    def test_invalid_max_attempts(self):
        with self.assertRaises(ValueError):
            self.store.enqueue("x", max_attempts=0)

    def test_decorator_register(self):
        @self.w.register("d")
        def d(p):
            return p * 2

        self.store.enqueue("d", 4)
        self.assertEqual(self.w.run_once().result, 8)


class ThreadedTests(unittest.TestCase):
    def _wait(self, store, n, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if store.counts().get("succeeded", 0) == n:
                return
            time.sleep(0.01)
        self.fail(f"timed out: {store.counts()}")

    def test_concurrent_workers_run_each_job_once(self):
        store = JobStore()  # in-memory, shared across threads
        w = Worker(store, poll_interval=0.01)
        seen, lock = [], threading.Lock()

        def h(p):
            with lock:
                seen.append(p)
            return p

        w.register("h", h)
        for i in range(50):
            store.enqueue("h", i)
        w.start(concurrency=4)
        try:
            self._wait(store, 50)
        finally:
            w.stop(5)
        self.assertEqual(sorted(seen), list(range(50)))

    def test_persistence_on_disk(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "q.db")
            s1 = JobStore(path)
            jid = s1.enqueue("h", 7)
            s2 = JobStore(path)
            w = Worker(s2)
            w.register("h", lambda p: p + 1)
            w.run_once()
            self.assertEqual(s1.get(jid).result, 8)


if __name__ == "__main__":
    unittest.main()
