import json
import subprocess

from dyetb.cli import main


def test_refactor_candidates(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=example", "-c", "user.email=dev@example.org",
                                        *args], cwd=tmp_path)
    git("init", "-q")
    source = tmp_path / "calc.py"
    source.write_text("def helper(n): return n + 3\ndef price(n): return helper(n)\n")
    (tmp_path / "test_price.py").write_text("""
import calc
def test_result(): assert calc.price(2) == 5
def test_implementation(monkeypatch):
    monkeypatch.setattr(calc, 'helper', lambda n: 9, raising=False)
    assert calc.price(2) == 9
""")
    git("add", ".")
    git("commit", "-qm", "base")
    source.write_text("def price(n): return n + 3\n")
    git("commit", "-qam", "inline helper")
    dest = tmp_path / "refactor.json"
    args = ["refactor", "HEAD~1", "HEAD", "test_price.py", "--path", str(tmp_path), "--json", str(dest)]
    assert main(args) == 2
    assert main(args + ["--trust-history"]) == 1
    assert json.loads(dest.read_text())["brittle_candidates"] == ["test_price.py::test_implementation"]
