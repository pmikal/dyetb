"""A finding judged by part of the tests must say so in the task an agent is handed, not only in the report."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(HERE)
sys.path.insert(0, TOOL)
from dyetb import tasks  # noqa: E402


def test_a_task_from_a_not_certain_finding_says_so(tmp_path):
    # tests/test_loader.py notices the break in lib/gamma.py, but reaches it by an import dyetb cannot read: it is not tried
    repo = str(tmp_path / "r")
    subprocess.run(["sh", os.path.join(HERE, "dynamic_import_case", "make_repo.sh"), repo], check=True, capture_output=True)
    r = subprocess.run([sys.executable, "-m", "dyetb", "check", "--base", "HEAD~1", "--no-cache", "--quiet", "--jobs", "1", "--json", "r.json", "--tasks", "tasks"],
                       cwd=repo, env={**os.environ, "PYTHONPATH": TOOL}, capture_output=True, text=True)
    found = [x for x in json.load(open(os.path.join(repo, "r.json")))["findings"] if x["file"] == "lib/gamma.py"]
    assert found, r.stdout + r.stderr
    for x in found:
        assert x["certain"] is False
        text = open(os.path.join(repo, "tasks", x["id"] + ".md")).read()
        assert text == x["task"]        # the same text goes into the report and the PR comment
        assert "NOT CERTAIN" in text.splitlines()[0] and "no test noticed" not in text
        assert "**Not certain:** " + x["checked_against"] in text and "may already notice" in text
        assert json.load(open(os.path.join(repo, "tasks", x["id"] + ".json")))["not_certain"] == x["checked_against"]


def test_a_task_from_a_certain_finding_is_unchanged(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    return 1\n")
    f = {"id": "0" * 12, "file": "a.py", "line": 2, "col": 11, "end_line": 2, "end_col": 12, "before": "1", "after": "2", "operator": "CR",
         "description": "changed `1` to `2`", "status": "survived", "results": {"tests/test_a.py::t": "passed"}}
    t = tasks.build(f, str(tmp_path))
    assert t["not_certain"] is None
    assert tasks.markdown(t).startswith("# dyetb task 000000000000: no test noticed a break at a.py:2\n") and "ertain" not in tasks.markdown(t)
