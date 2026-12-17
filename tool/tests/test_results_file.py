"""A pytest run whose results file is unreadable (a run stopped while writing it) is a run without
results, not an internal error of dyetb; the plugin writes the file whole or not at all."""
import json
import os
import subprocess

from dyetb.workspace import Workspace


def _repo(tmp_path, conftest=""):
    (tmp_path / "test_a.py").write_text("def test_one():\n    assert True\n")
    (tmp_path / "conftest.py").write_text(conftest)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return Workspace(src_root=str(tmp_path))


CUT = """
import os, pytest
@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    p = os.environ.get("DYETB_RESULTS")
    if p:
        open(p, "w").write('{"tests": {')
"""


def test_cut_results_file_is_no_results(tmp_path):
    ws = _repo(tmp_path, CUT)
    try:
        r = ws.run_pytest(files=["test_a.py"], timeout=60)
    finally:
        ws.close()
    assert r.tests == {}
    assert r.crashed


def test_whole_results_file(tmp_path):
    ws = _repo(tmp_path)
    try:
        r = ws.run_pytest(files=["test_a.py"], timeout=60)
    finally:
        ws.close()
    assert list(r.tests) == ["test_a.py::test_one"]
    assert not r.crashed


def test_plugin_writes_by_rename(tmp_path, monkeypatch):
    from dyetb import plugin
    path = tmp_path / "res.json"
    monkeypatch.setenv("DYETB_RESULTS", str(path))

    class S:
        testsfailed = 0
    plugin.pytest_sessionfinish(S(), 0)
    assert json.loads(path.read_text())["exitstatus"] == 0
    assert not os.path.exists(str(path) + ".part")
