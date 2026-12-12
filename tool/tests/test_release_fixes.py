"""Portable runners for the six regression fixtures also exercised by regress.sh."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("case", [
    "lazy", "subproc", "subproc_helper", "collect_crash", "subproc_flaky", "fork",
])
def test_release_fix(case, tmp_path):
    fixture = HERE / (case + "_case")
    repo = tmp_path / "repo"
    shutil.copytree(fixture / "repo" if case == "fork" else fixture, repo)
    env = dict(os.environ, TMPDIR=str(tmp_path), PYTHONPATH=str(HERE.parent))
    if case == "fork":
        if not hasattr(os, "fork"):
            pytest.skip("requires a POSIX fork server")
        env["PYTHONPATH"] += os.pathsep + str(fixture / "extlib")
        plain = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], env=env,
                               cwd=repo, capture_output=True, text=True, timeout=60)
        (tmp_path / "plain.txt").write_text(plain.stdout + plain.stderr + f"\nplain exit {plain.returncode}\n")
    report = tmp_path / "check.json"
    proc = subprocess.run([sys.executable, "-m", "dyetb", "check", "--all", "--no-cache",
                           "--quiet", "--json", str(report)], cwd=repo, env=env, text=True,
                          capture_output=True, timeout=150)
    (tmp_path / "exits.txt").write_text(f"check exit {proc.returncode}\n")
    (tmp_path / "report.txt").write_text(proc.stdout)
    (tmp_path / "stderr.txt").write_text(proc.stderr)
    arg = tmp_path if case in ("fork", "collect_crash") else report
    oracle = subprocess.run([sys.executable, str(HERE / f"check_{case}_case.py"), str(arg),
                             str(fixture / "expected.json")], capture_output=True, text=True, env=env)
    assert oracle.returncode == 0 and "PASS" in oracle.stdout, (oracle.stdout, oracle.stderr, proc.stdout, proc.stderr)
    if case == "fork":
        assert json.loads(report.read_text())["fork_server"].get("dropped")
