"""The narrow key (xcache.narrow_pyproject, key_mode): pyproject.toml's part of an entry's key leaves out the
[project] metadata and dependency lists; it falls back to the file's own content when the environment cannot
be fingerprinted."""
import dyetb.xcache as x

BASE = b"""
[project]
name = "demo"
version = "0.1.0"
dependencies = ["requests>=2"]
scripts = {demo = "demo:main"}

[project.optional-dependencies]
fast = ["ujson"]

[dependency-groups]
dev = ["pytest"]

[tool.pytest.ini_options]
testpaths = ["tests"]
"""


def test_project_metadata_and_dependencies_left_out():
    h = x.narrow_pyproject(BASE)
    assert h and h.startswith("n")
    other = (BASE.replace(b'"0.1.0"', b'"0.2.0"').replace(b"requests>=2", b"requests>=2.31")
             .replace(b'"ujson"', b'"orjson"').replace(b'["pytest"]', b'["pytest", "ruff"]')
             .replace(b'name = "demo"', b'name = "demo2"\ndescription = "x"'))
    assert x.narrow_pyproject(other) == h
    assert x.narrow_pyproject(BASE + b"\n# a comment\n") == h


def test_the_rest_counts():
    h = x.narrow_pyproject(BASE)
    assert x.narrow_pyproject(BASE.replace(b'testpaths = ["tests"]', b'testpaths = ["t"]')) != h
    assert x.narrow_pyproject(BASE.replace(b'"demo:main"', b'"demo:run"')) != h       # scripts stay in the key
    assert x.narrow_pyproject(BASE + b'\n[build-system]\nrequires = ["hatchling"]\n') != h


def test_not_toml_falls_back():
    assert x.narrow_pyproject(b"[project\nname=") is None


def test_key_mode_fail_safe(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_bytes(BASE)
    assert x.key_mode(str(tmp_path)) == ("narrow", None)
    monkeypatch.setattr(x, "packages", lambda: {})
    mode, why = x.key_mode(str(tmp_path))
    assert mode == "file" and "installed packages" in why


def test_key_mode_own_command(tmp_path):
    (tmp_path / "pyproject.toml").write_bytes(BASE)
    (tmp_path / ".dyetb.toml").write_text('[[roots]]\npath = ""\ncommand = ["pytest"]\n')
    mode, why = x.key_mode(str(tmp_path))
    assert mode == "file" and "own command" in why


def test_xcache_key_sha(tmp_path):
    (tmp_path / "pyproject.toml").write_bytes(BASE)
    xc = x.XCache(str(tmp_path / "cache"), str(tmp_path))
    assert xc.key_mode == "narrow"
    assert xc.key_sha("pyproject.toml") == x.narrow_pyproject(BASE)
    assert xc.key_sha("pyproject.toml") != xc.sha("pyproject.toml")
    assert xc._legacy()
    assert xc.file_key("tests/test_a.py") != xc.file_key("tests/test_a.py", legacy=True)
