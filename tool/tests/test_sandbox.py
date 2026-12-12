"""Offline checks for the Docker boundary, plus an opt-in real engine test."""
import io
import json
import os
import subprocess
import tarfile
import time
from unittest.mock import MagicMock

import pytest

from dyetb import sandbox


def snapshot(root, files=None, git=False):
    data = io.BytesIO()
    sandbox._snapshot(data, root, files or {}, time.monotonic() + 10, git)
    with tarfile.open(fileobj=data) as archive:
        return {f.name: archive.extractfile(f).read() for f in archive}


def test_snapshot(tmp_path):
    for name in ("app.py", "test_tokens.py", ".git/config", ".git/hooks/pre-commit", ".aws/credentials",
                 ".env", ".venv/t.py", ".dyetb/cache/t", "secrets.json", "x.pem", "key.pfx", ".ssh/id_rsa"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name)
    assert snapshot(tmp_path, {"tests/test_x.py": b"pass", "intent.json": "{}"}) == {
        "app.py": b"app.py", "test_tokens.py": b"test_tokens.py",
        "tests/test_x.py": b"pass", "intent.json": b"{}"}
    assert not (tmp_path / "tests").exists()
    assert set(snapshot(tmp_path, git=True)) == {"app.py", "test_tokens.py", ".git/config"}


@pytest.mark.parametrize("name", ["../x", "/tmp/input", "t/../x", "x.py", ".env", ".git/config", "C:\\x"])
def test_overlay_does_not_replace_or_escape(tmp_path, name):
    (tmp_path / "x.py").write_text("original")
    with pytest.raises(sandbox.SandboxError):
        snapshot(tmp_path, {name: b"bad"})
    assert (tmp_path / "x.py").read_text() == "original"


def test_no_symlinks(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    with pytest.raises(sandbox.SandboxError, match="symlink"):
        snapshot(tmp_path)


def test_refuse_remote_and_missing_docker(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://example.invalid:2376")
    with pytest.raises(sandbox.SandboxError, match="local Docker"):
        sandbox.run(tmp_path, "local", ["check"], 5)
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(sandbox.SandboxError, match="Docker"):
        sandbox.run(tmp_path, "local", ["check"], 5)
    with pytest.raises(sandbox.SandboxTimeout):
        sandbox.run(tmp_path, "local", ["check"], 0)


def mock_engine(monkeypatch, response, rc):
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    popen = MagicMock()
    proc = popen.return_value.__enter__.return_value
    proc.stdout.read.return_value = json.dumps(response).encode()
    proc.wait.return_value = rc
    monkeypatch.setattr(subprocess, "Popen", popen)
    return popen, proc


def test_no_mounts_no_network_and_match_exit_status(tmp_path, monkeypatch):
    report = {"schema_version": 1, "tool": "dyetb intent", "exit": 1}
    popen, _ = mock_engine(monkeypatch, report, 1)
    args = ["intent", "spec.json"]
    assert sandbox.run(tmp_path, "local:approved", args, 10) == report
    command = popen.call_args.args[0]
    assert set(command) >= {"--network=none", "--cap-drop=ALL", "--read-only", "--security-opt=no-new-privileges",
                            "--pull=never", "--user=65534:65534", "--pids-limit=128", "--memory=2g", "--cpus=2"}
    assert not {"--mount", "--volume", "-v"}.intersection(command)
    assert str(tmp_path) not in " ".join(command)
    assert command[-2:] == args


@pytest.mark.parametrize("response,rc", [
    ({"schema_version": 1, "exit": 1, "tool": "dyetb verify"}, 0),
    ({"schema_version": 1, "exit": 0, "tool": "dyetb intent"}, 0),
    ({}, 0), (None, 125),
])
def test_bad_reports_and_runtime_failures(tmp_path, monkeypatch, response, rc):
    mock_engine(monkeypatch, response, rc)
    with pytest.raises(sandbox.SandboxError):
        sandbox.run(tmp_path, "local", ["verify"], 10)


def test_timeout_removes_daemon_container(tmp_path, monkeypatch):
    popen, proc = mock_engine(monkeypatch, None, 0)
    proc.wait.side_effect = subprocess.TimeoutExpired("docker", 1)
    remove = MagicMock()
    monkeypatch.setattr(subprocess, "run", remove)
    with pytest.raises(sandbox.SandboxTimeout):
        sandbox.run(tmp_path, "local", ["intent"], 10)
    proc.kill.assert_called()
    command = popen.call_args.args[0]
    assert remove.call_args.args[0][-3:] == ["rm", "-f", command[command.index("--name") + 1]]


@pytest.mark.skipif(not os.environ.get("DYETB_SANDBOX_IMAGE"), reason="requires a prebuilt local Docker image")
def test_real_docker(tmp_path, monkeypatch):
    monkeypatch.setenv("DYETB_MOCK_CREDENTIAL", "should not cross the boundary")
    row = {"id": "sandbox", "expectation": "isolated", "test": "test_trial.py::test_isolated"}
    files = {"req.json": json.dumps({"requirements": [row]}),
             "test_trial.py": """import os
def test_isolated():
    assert 'DYETB_MOCK_CREDENTIAL' not in os.environ
    assert os.getuid() != 0
    open('private_file', 'w').close()
"""}
    result = sandbox.run(tmp_path, os.environ["DYETB_SANDBOX_IMAGE"], ["intent", "req.json"], 45, files=files)
    assert result["results"][0]["verdict"] == "passed"
    assert not list(tmp_path.iterdir())
