"""A broken runner must never earn an agent a verified repair."""
import time
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from dyetb import verify
from dyetb.workspace import RunResult


def result(a="passed", b="passed", **kwargs):
    tests = {"a": {"outcome": a}, "b": {"outcome": b}}
    return RunResult(tests, [], returncode=int("failed" in (a, b)), **kwargs)


@pytest.mark.parametrize("runs,verified", [
    ([result(), result(), result("failed"), result("failed")], True),
    ([result("skipped"), result(), result("failed"), result("failed")], False),
    ([result(), result(), result("failed"), result(b="failed")], False),
    ([result(), result(), result("failed", crashed=True), result("failed")], False),
    ([result(), result(), result("failed", timed_out=True), result("failed")], False),
    ([result(), result(), result("failed", collect_failed={"t": "error"}), result("failed")], False),
    ([result(), result(), result("error"), result("error")], False),
])
def test_repeatable_evidence(tmp_path, monkeypatch, runs, verified):
    source = tmp_path / "example.py"
    source.write_bytes(b"pass")
    ws = Mock(roots=None)
    ws.path.return_value = source
    ws.run_pytest.side_effect = runs
    ws.swap.return_value = nullcontext()
    task = dict(id="1", file="example.py", line=1, file_sha256=verify.T.sha(b"pass"))
    monkeypatch.setattr(verify.T, "apply", lambda raw, task: b"pass")
    code, record = verify._one(ws, task, "test_example.py", time.perf_counter()+60, None)
    assert (code == verify.VERIFIED) == verified
    if verified:
        assert record["caught_by"] == ["a"]
