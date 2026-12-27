"""The test intelligence layer end to end, on small repos made to break it. In each: record a full run, merge,
change one thing, select. A test whose outcome the change can alter must never be in `skip`."""
import json
import os
import subprocess
import sys
import textwrap

import pytest

TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pytestmark = pytest.mark.skipif(sys.version_info < (3, 12), reason="records through sys.monitoring")


class Repo:
    def __init__(self, d, files):
        self.d = str(d)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("DYETB", "PYTEST", "GITHUB", "COV"))}
        self.env.update(PYTHONPATH=TOOL, PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_GLOBAL="/dev/null")
        self.write({"pytest.ini": "[pytest]\npythonpath = .\n", ".gitignore": ".dyetb/\n__pycache__/\n.pytest_cache/\n", **files})
        self.git("init", "-q")
        self.commit()

    def write(self, files):
        for p, t in files.items():
            f = os.path.join(self.d, p)
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w") as fh:
                fh.write(textwrap.dedent(t))

    def git(self, *a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=self.d, check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x", "--allow-empty")

    def cli(self, *a, env=None, ok=(0,)):
        p = subprocess.run([sys.executable, "-m", "dyetb", *a], cwd=self.d, env={**self.env, **(env or {})}, capture_output=True, text=True)
        assert p.returncode in ok, p.stdout + p.stderr
        return p

    def record(self, *args, env=None, ok=(0, 1), merge=True):
        self.cli("record", "--", sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", *args, env=env, ok=ok)
        return json.loads(self.cli("merge", ".dyetb/records", "--json", env=env).stdout) if merge else None

    def plan(self, cmd="select", *a, env=None, ok=(0,)):
        d = json.loads(self.cli(cmd, "--json", "-", *a, env=env, ok=ok).stdout)
        self.last = {t["id"].split("::", 1)[-1]: t for t in d["run"]["tests"]}
        self.full = d
        return {s.split("::", 1)[-1] for s in d["skip"]}


@pytest.fixture
def repo(tmp_path):
    return lambda files: Repo(tmp_path, files)


CALC = {"app/__init__.py": "", "app/calc.py": """
    LIMIT = 10
    def add(a, b):
        return a + b
    def lim(x):
        return min(x, LIMIT)
    def unused():
        return 3
    """, "tests/test_calc.py": """
    from app import calc
    def test_add():
        assert calc.add(1, 2) == 3
    def test_add_again():
        assert calc.add(2, 2) == 4
    def test_lim():
        assert calc.lim(50) == 10
    """}


def test_a_function_used_by_two_tests_is_recorded_for_both(repo):
    r = repo(CALC)
    r.record()
    assert r.plan() == {"test_add", "test_add_again", "test_lim"}
    r.write({"app/calc.py": CALC["app/calc.py"].replace("a + b", "a - b")})
    assert r.plan() == {"test_lim"}


def test_constant_body_comment_and_new_function(repo):
    r = repo(CALC)
    r.record()
    src = CALC["app/calc.py"]
    r.write({"app/calc.py": src.replace("LIMIT = 10", "LIMIT = 11")})
    assert r.plan() == {"test_add", "test_add_again"}
    assert r.plan("select", "--model", "module") == set()
    r.write({"app/calc.py": src.replace("return 3", "return 4").replace("LIMIT", "# note\n    LIMIT", 1)})
    assert len(r.plan()) == 3
    r.write({"app/calc.py": src.rstrip(" ") + "    def brand_new():\n        return 1\n"})
    assert len(r.plan()) == 3


def test_memoized_function_reaches_later_tests(repo):
    r = repo({"m.py": """
        import functools
        @functools.lru_cache
        def table():
            return build()
        def build():
            return {"a": 1}
        """, "test_m.py": """
        import m
        def test_one():
            assert m.table()["a"] == 1
        def test_two():
            assert m.table()["a"] > 0
        """})
    r.record()
    assert len(r.plan()) == 2
    r.write({"m.py": open(os.path.join(r.d, "m.py")).read().replace('"a": 1', '"a": -1')})
    assert r.plan() == set()


def test_lazy_global_reaches_later_tests(repo):
    r = repo({"m.py": """
        _x = None
        def get():
            global _x
            if _x is None:
                _x = make()
            return _x
        def make():
            return 5
        """, "test_m.py": """
        import m
        def test_one():
            assert m.get() == 5
        def test_two():
            assert m.get() == 5
        """})
    r.record()
    r.write({"m.py": open(os.path.join(r.d, "m.py")).read().replace("return 5", "return 6")})
    assert r.plan() == set()


def test_wide_fixtures_reach_every_user(repo):
    r = repo({"m.py": "def make():\n    return 5\ndef close():\n    return 1\n", "conftest.py": """
        import pytest, m
        @pytest.fixture(scope="session")
        def thing():
            yield m.make()
            assert m.close()
        """, "test_a.py": "def test_one(thing):\n    assert thing == 5\ndef test_two(thing):\n    assert thing == 5\ndef test_none():\n    pass\n"})
    r.record()
    r.write({"m.py": "def make():\n    return 6\ndef close():\n    return 1\n"})
    assert r.plan() == {"test_none"}
    r.write({"m.py": "def make():\n    return 5\ndef close():\n    return 0\n"})
    assert r.plan() == {"test_none"}


def test_generators_resumed_in_another_test(repo):
    r = repo({"m.py": "def gen():\n    yield 1\n    yield 2\n    yield 3\n", "test_m.py": """
        import m
        g = m.gen()
        def test_one():
            assert next(g) == 1
        def test_two():
            assert next(g) == 2
        """})
    r.record()
    r.write({"m.py": "def gen():\n    yield 1\n    yield 9\n    yield 3\n"})
    assert r.plan() == set()


def test_added_override_and_added_dunder(repo):
    r = repo({"m.py": "class A:\n    def f(self):\n        return 1\nclass B(A):\n    def g(self):\n        return 2\n", "test_m.py": """
        import m
        def test_f():
            assert m.B().f() == 1
        def test_truth():
            assert m.B()
        def test_other():
            pass
        """})
    r.record()
    r.write({"m.py": "class A:\n    def f(self):\n        return 1\nclass B(A):\n    def g(self):\n        return 2\n    def f(self):\n        return 7\n"})
    assert "test_f" not in r.plan() and "test_other" in r.plan()
    r.write({"m.py": "class A:\n    def f(self):\n        return 1\nclass B(A):\n    def g(self):\n        return 2\n    def __bool__(self):\n        return False\n"})
    assert "test_truth" not in r.plan()


def test_changed_base_class_through_a_subclass_and_an_alias(repo):
    r = repo({"base.py": "class A:\n    size = 1\n", "mid.py": "from base import A as Root\nclass B(Root):\n    pass\n",
              "test_m.py": "import mid\ndef test_size():\n    assert getattr(mid.B(), 'si' + 'ze') == 1\ndef test_other():\n    pass\n"})
    r.record()
    r.write({"base.py": "class A:\n    size = 2\n"})
    assert "test_size" not in r.plan()


def test_registry_and_enumeration(repo):
    r = repo({"reg.py": "R = {}\ndef register(f):\n    R[f.__name__] = f\n    return f\n",
              "plug.py": "from reg import register\n@register\ndef a():\n    return 1\n",
              "ns.py": "x = 1\n",
              "test_m.py": """
        import reg, plug, ns
        def test_count():
            assert len(reg.R) == 1
        def test_names():
            assert [n for n in vars(ns) if not n.startswith('_')] == ['x']
        """})
    r.record()
    r.write({"plug.py": "from reg import register\n@register\ndef a():\n    return 1\n@register\ndef b():\n    return 2\n"})
    assert "test_count" not in r.plan()
    r.git("checkout", "-q", ".")
    r.write({"ns.py": "x = 1\ny = 2\n"})
    assert "test_names" not in r.plan()


def test_data_files_listings_and_probes(repo):
    r = repo({"d/a.txt": "1", "test_m.py": """
        import os
        def test_read():
            assert open('d/a.txt').read() == '1'
        def test_list():
            assert os.listdir('d') == ['a.txt']
        def test_probe():
            assert not os.path.exists('d/b.txt')
        def test_free():
            pass
        """})
    r.record()
    assert len(r.plan()) == 4
    r.write({"d/a.txt": "2"})
    assert r.plan() == {"test_list", "test_probe", "test_free"}
    r.write({"d/a.txt": "1", "d/b.txt": "1"})
    assert r.plan() == {"test_read", "test_free"}


def test_new_module_conftest_and_config(repo):
    r = repo({"m.py": "try:\n    import fast as impl\nexcept ImportError:\n    impl = None\n", "sub/test_s.py": "def test_s():\n    pass\n",
              "test_m.py": "import m\ndef test_impl():\n    assert m.impl is None\ndef test_free():\n    pass\n"})
    r.record()
    r.write({"fast.py": "x = 1\n"})
    assert "test_impl" not in r.plan() and "test_s" in r.plan()
    os.unlink(os.path.join(r.d, "fast.py"))
    r.write({"sub/conftest.py": "import pytest\n@pytest.fixture(autouse=True)\ndef boom():\n    assert 0\n"})
    assert r.plan() == {"test_impl", "test_free"}
    os.unlink(os.path.join(r.d, "sub/conftest.py"))
    r.write({"pytest.ini": "[pytest]\npythonpath = .\naddopts = -x\n"})
    assert r.plan() == set() and set(t["code"] for t in r.last.values()) == {"configuration-changed"}


def test_subprocess_flaky_failed_and_parametrized(repo):
    r = repo({"m.py": "def f(x):\n    return x\n", "test_m.py": """
        import os, subprocess, sys, pytest, m
        def test_sub():
            subprocess.run([sys.executable, '-c', 'pass'], check=True)
        def test_fail():
            assert 0
        def test_flaky():
            p = '/tmp/dyetb-flaky-' + os.environ['FLAKY']
            seen = os.path.exists(p)
            open(p, 'w').close()
            assert seen
        @pytest.mark.parametrize('x', [1, 'a b', 'é::]'])
        def test_p(x):
            assert m.f(x) == x
        """})
    env = {"FLAKY": str(os.getpid())}
    r.record(env=env)
    r.record(env=env)
    skip = r.plan()
    assert len(skip) == 3 and all(s.startswith("test_p[") for s in skip)
    assert r.last["test_sub"]["code"] == "unseen-input"
    assert r.last["test_flaky"]["code"] in ("unreliable", "last-outcome-failed")


def test_branches_keep_each_others_observations(repo):
    r = repo(CALC)
    r.record()
    r.write({"app/calc.py": CALC["app/calc.py"].replace("a + b", "b + a")})
    r.commit()
    r.record()
    assert len(r.plan()) == 3
    assert len(r.plan("select", "--head", "HEAD~1")) == 3


def test_reuse_is_stricter(repo):
    r = repo({"m.py": "import os, time\ndef env():\n    return os.environ.get('MODE')\ndef now():\n    return time.time()\ndef f():\n    return 1\n",
              "test_env.py": "import m\ndef test_env():\n    assert m.env() is None\n", "test_now.py": "import m\ndef test_now():\n    assert m.now()\n",
              "test_f.py": "import m\ndef test_f():\n    assert m.f()\n"})
    r.record(env={"DYETB_KEY": "k"})
    assert r.plan("reuse", env={"DYETB_KEY": "k"}) == {"test_f"}
    assert r.last["test_env"]["code"] == "undeclared-environment" and r.last["test_now"]["code"] == "input-outside-model"
    assert len(r.plan("select")) == 3


@pytest.mark.skipif(int(pytest.__version__.split(".")[0]) < 9, reason="pytest reports each subTest from version 9")
def test_a_failed_subtest_is_recorded_as_a_failure(repo):
    r = repo({**CALC, "tests/test_sub.py": """
        import unittest
        from app import calc
        class T(unittest.TestCase):
            def test_sub(self):
                with self.subTest("wrong"):
                    self.assertEqual(calc.add(1, 1), 3)
        """})
    r.record(ok=(1,), env={"DYETB_KEY": "k"})
    assert "T::test_sub" not in r.plan("reuse", env={"DYETB_KEY": "k"})
    assert "test_add" in r.plan("reuse", env={"DYETB_KEY": "k"})
    assert "T::test_sub" not in r.plan()       # it fails now: select always runs it


def test_unsigned_tampered_and_dirty_records_are_not_reused(repo):
    r = repo(CALC)
    r.record()
    assert r.plan("reuse") == set() and r.last["test_add"]["code"] == "unsigned-record"
    assert len(r.plan("reuse", "--accept-unsigned")) == 3
    os.unlink(os.path.join(r.d, ".dyetb/index.sqlite"))
    r.cli("record", "--out", ".dyetb/two", "--", sys.executable, "-m", "pytest", "-q", env={"DYETB_KEY": "k"})
    f = next(os.path.join(r.d, ".dyetb/two", n) for n in os.listdir(os.path.join(r.d, ".dyetb/two")) if n.endswith(".jsonl"))
    with open(f, "a") as fh:
        fh.write("\n")
    r.cli("merge", ".dyetb/two", env={"DYETB_KEY": "k"})
    assert r.plan("reuse") == set()


def test_merge_is_idempotent_and_survives_bad_files(repo):
    r = repo(CALC)
    r.record()
    again = json.loads(r.cli("merge", ".dyetb/records", "--json").stdout)
    assert again["counts"]["duplicate"] == 1 and again["counts"]["tests"] == 0
    d = os.path.join(r.d, ".dyetb/records")
    f = next(os.path.join(p, n) for p, _, ns in os.walk(d) for n in ns if n.endswith(".jsonl"))
    os.unlink(os.path.join(r.d, ".dyetb/index.sqlite"))
    lines = open(f).read().splitlines()
    cut = [x for x in lines if '"k":"end"' not in x and '"k":"mods"' not in x]
    os.unlink(f)
    open(f + ".part", "w").write("\n".join(cut) + '\n{"k":"te')
    open(os.path.join(d, "junk.jsonl"), "w").write("not json\n")
    got = json.loads(r.cli("merge", ".dyetb/records", "--json").stdout)
    assert got["counts"]["incomplete"] == 1 and got["counts"]["unreadable"] == 1
    assert r.plan() == set() and r.last["test_add"]["code"] == "incomplete-record"


def test_no_index_runs_everything(repo):
    r = repo(CALC)
    assert r.plan(ok=(3,)) == set() and r.full["fallback"]["code"] == "no-usable-index"


def test_exit_code_and_outcomes_are_the_commands_own(repo):
    r = repo({"test_m.py": "def test_a():\n    assert 0\n"})
    assert r.cli("record", "--", sys.executable, "-m", "pytest", "-q", ok=(1,)).returncode == 1
    r.cli("record", "--", sys.executable, "-c", "raise SystemExit(7)", ok=(7,))


def test_plan_is_applied_and_only_to_its_own_tree(repo):
    r = repo(CALC)
    r.record()
    r.write({"app/calc.py": CALC["app/calc.py"].replace("a + b", "b + a")})
    r.commit()
    r.cli("select", "--json", ".dyetb/plan.json")
    out = r.cli("record", "--plan", ".dyetb/plan.json", "--", sys.executable, "-m", "pytest", "-q").stdout
    assert "2 passed, 1 deselected" in out
    r.write({"app/calc.py": CALC["app/calc.py"]})
    r.commit()
    out = r.cli("record", "--plan", ".dyetb/plan.json", "--", sys.executable, "-m", "pytest", "-q").stdout
    assert "3 passed" in out and "deselected" not in out


def test_measure_reports_missed_failures(repo):
    r = repo(CALC)
    r.record()
    r.cli("select", "--json", ".dyetb/plan.json")
    r.write({"tests/test_calc.py": CALC["tests/test_calc.py"].replace("== 10", "== 11")})
    r.cli("record", "--out", ".dyetb/full", "--", sys.executable, "-m", "pytest", "-q", ok=(1,))
    d = json.loads(r.cli("measure", "--plan", ".dyetb/plan.json", "--records", ".dyetb/full", "--json").stdout)
    assert d["plan"]["missed_deterministic_failures"] == 1


def test_archives_and_generated_files_git_ignores(repo):
    import zipfile
    r = repo({"test_m.py": "import sys\nsys.path.insert(0, 'z.zip')\nimport zmod, gen\ndef test_z():\n    assert zmod.f() == gen.V\n"})
    with zipfile.ZipFile(os.path.join(r.d, "z.zip"), "w") as z:
        z.writestr("zmod.py", "def f():\n    return 1\n")
    r.write({"gen.py": "V = 1\n", ".gitignore": ".dyetb/\n__pycache__/\ngen.py\n"})
    r.commit()
    r.record()
    assert r.plan() == {"test_z"}
    r.write({"gen.py": "V = 2\n"})
    assert r.plan() == set()
    r.write({"gen.py": "V = 1\n"})
    with zipfile.ZipFile(os.path.join(r.d, "z.zip"), "w") as z:
        z.writestr("zmod.py", "def f():\n    return 2\n")
    assert r.plan() == set()


def test_configuration_that_matters_and_that_does_not(repo):
    r = repo({**CALC, "pyproject.toml": "[project]\nname='x'\nversion='1'\ndependencies=['a']\n[tool.ruff]\nx=1\n[tool.other]\ny=1\n"})
    r.record()
    r.write({"pyproject.toml": "[project]\nname='x'\nversion='2'\ndependencies=['a']\n[tool.ruff]\nx=2\n[tool.other]\ny=1\n"})
    assert len(r.plan()) == 3
    r.write({"pyproject.toml": "[project]\nname='x'\nversion='2'\ndependencies=['b']\n[tool.ruff]\nx=2\n[tool.other]\ny=1\n"})
    assert r.plan() == set() and len(r.plan("select", "--env", "current")) == 3
    r.write({"pyproject.toml": "[project]\nname='x'\nversion='2'\ndependencies=['b']\n[tool.ruff]\nx=2\n[tool.other]\ny=2\n"})
    assert r.plan("select", "--env", "current") == set()


def test_options_and_declared_variables_are_part_of_the_environment(repo):
    r = repo({**CALC, "m.py": "import os\ndef mode():\n    return os.environ.get('MODE')\n", "test_e.py": "import m\ndef test_e():\n    assert m.mode() == 'a'\n"})
    e = {"DYETB_KEY": "k", "DYETB_REUSE_ENV": "MODE", "MODE": "a"}
    r.record(env=e)
    assert "test_e" in r.plan("reuse", env=e)
    assert r.plan("reuse", env={**e, "MODE": "b"}) == set()
    assert r.plan("reuse", env={**e, "TZ": "Asia/Tokyo"}) == set()
    r.cli("reuse", "--json", ".dyetb/p.json", env=e)
    run = ["record", "--plan", ".dyetb/p.json", "--", sys.executable, "-m", "pytest"]
    assert "4 deselected" in r.cli(*run, "-q", env=e, ok=(5,)).stdout
    assert "deselected" not in r.cli(*run, "-W", "error", env=e).stdout


def test_untracked_files_and_unknown_revisions(repo):
    r = repo({"m.py": "try:\n    import fast as impl\nexcept ImportError:\n    impl = None\n", "test_m.py": "import m\ndef test_impl():\n    assert m.impl is None\n"})
    r.write({"notes.md": "x"})
    r.record()
    assert r.plan() == {"test_impl"}
    r.write({"fast.py": "x = 1\n"})
    assert r.plan() == set()
    os.unlink(os.path.join(r.d, "fast.py"))
    import shutil
    shutil.rmtree(os.path.join(r.d, ".git"))        # another history: the recorded revision is not here
    r.git("init", "-q")
    r.write({"other.md": "y"})
    r.commit()
    assert r.plan() == set() and r.last["test_impl"]["code"] == "recorded-tree-unknown"


def test_compressed_records_keep_their_signature_and_identity(repo):
    r = repo(CALC)
    e = {"DYETB_KEY": "k"}
    r.cli("record", "--gzip", "--out", ".dyetb/z", "--", sys.executable, "-m", "pytest", "-q", env=e)
    assert sorted(n.split(".", 1)[1] for n in os.listdir(os.path.join(r.d, ".dyetb/z"))) == ["jsonl.gz", "jsonl.sig"]
    r.cli("merge", ".dyetb/z", env=e)
    assert len(r.plan("reuse", env=e)) == 3


SCHEMAS = os.path.join(os.path.dirname(TOOL), "docs", "contract", "schemas")


@pytest.mark.skipif(not os.path.isdir(SCHEMAS), reason="the contract folder is not here")
def test_live_output_matches_the_contract(repo):
    """With DYETB_WRITE_FIXTURES=DIR the outputs are also saved as the contract's example fixtures."""
    js = pytest.importorskip("jsonschema")
    keep = os.environ.get("DYETB_WRITE_FIXTURES")

    def check(name, schema, text):
        with open(os.path.join(SCHEMAS, schema + ".schema.json")) as fh:
            sc = json.load(fh)
        js.Draft202012Validator.check_schema(sc)
        for doc in text.splitlines() if schema == "record" else [text]:
            js.validate(json.loads(doc), sc)
        if keep:
            with open(os.path.join(keep, name), "w") as fh:
                fh.write(text.replace(r.d, "/repo") if text.endswith("\n") else text.replace(r.d, "/repo") + "\n")
    e = {"DYETB_KEY": "example-key"}
    r = repo({**CALC, "tests/test_time.py": "import subprocess, sys\ndef test_child():\n    subprocess.run([sys.executable, '-c', ''], check=True)\n"})
    rec = ["record", "--run-id", "example-1", "--shard", "1/1", "--out", ".dyetb/records", "--", sys.executable, "-m", "pytest", "-q"]
    r.cli(*rec, env=e)
    f = next(n for n in os.listdir(os.path.join(r.d, ".dyetb/records")) if n.endswith(".jsonl"))
    check("record.jsonl", "record", open(os.path.join(r.d, ".dyetb/records", f)).read())
    check("merge.json", "merge", r.cli("merge", ".dyetb/records", "--json", env=e).stdout)
    r.write({"app/calc.py": CALC["app/calc.py"].replace("a + b", "a - b"), "tests/test_new.py": "def test_new():\n    pass\n"})
    r.commit()
    r.cli("select", "--base", "HEAD~1", "--json", ".dyetb/plan.json")
    check("select.json", "plan", open(os.path.join(r.d, ".dyetb/plan.json")).read())
    check("reuse.json", "plan", r.cli("reuse", "--group", "test", "--json", env=e).stdout)
    check("select-fallback.json", "plan", r.cli("select", "--index", "missing.sqlite", "--json", ok=(3,)).stdout)
    r.cli("record", "--out", ".dyetb/full", "--run-id", "example-2", "--", sys.executable, "-m", "pytest", "-q", ok=(1,), env=e)
    check("measure.json", "measure", r.cli("measure", "--plan", ".dyetb/plan.json", "--records", ".dyetb/full", "--json").stdout)


def test_caches_filled_in_place(repo):
    r = repo({"m.py": """
        import json
        class Memo:
            def __init__(self):
                self._d = {}
            def __call__(self, k):
                if k not in self._d:
                    self._d[k] = self.make(k)
                return self._d[k]
            def make(self, k):
                return helper(k)
        def helper(k):
            return k * 2
        memo = Memo()
        CONF = {}
        def conf():
            try:
                return CONF["x"]
            except KeyError:
                CONF["x"] = json.load(open("c.json"))
                return CONF["x"]
        def memoize(f):
            seen = {}
            def inner(x):
                if x in seen:
                    return seen[x]
                seen[x] = f(x)
                return seen[x]
            return inner
        @memoize
        def slow(x):
            return x + 1
        """, "c.json": "5", "test_m.py": "import m\n" + "".join(
            "def test_%s%d():\n    assert m.%s\n" % (n, i, e) for i in (1, 2) for n, e in (("memo", "memo(2) == 4"), ("conf", "conf() == 5"), ("slow", "slow(1) == 2")))})
    r.record()
    src = open(os.path.join(r.d, "m.py")).read()
    assert len(r.plan()) == 6
    r.write({"m.py": src.replace("k * 2", "k * 3")})
    assert not {"test_memo1", "test_memo2"} & r.plan()
    r.write({"m.py": src.replace("x + 1", "x + 2")})
    assert not {"test_slow1", "test_slow2"} & r.plan()
    r.write({"m.py": src, "c.json": "6"})
    assert not {"test_conf1", "test_conf2"} & r.plan() and "test_memo1" in r.plan()


def test_a_cache_with_a_nested_function_and_a_shard(repo):
    r = repo({"m.py": """
        class P:
            memo = {}
            def get(self, k):
                def key(x):
                    return x
                if key(k) not in self.memo:
                    self.memo[key(k)] = work(k)
                return self.memo[key(k)]
        def work(k):
            return k + 1
        """, "test_a.py": "import m\ndef test_1():\n    assert m.P().get(1) == 2\ndef test_2():\n    assert m.P().get(1) == 2\n",
              "test_b.py": "import only_b\ndef test_b():\n    assert only_b.X\n", "only_b.py": "X = 1\n"})
    r.record("--deselect", "test_b.py::test_b")
    src = open(os.path.join(r.d, "m.py")).read()
    r.write({"only_b.py": "X = 2\n"})
    assert r.plan() == {"test_1", "test_2"}
    r.write({"only_b.py": "X = 1\n", "m.py": src.replace("k + 1", "k + 3")})
    assert r.plan() == set()


def test_a_cache_on_an_object_counts_only_when_the_object_is_shared(repo):
    m = """
        class C:
            def __init__(self):
                self._v = None
            def get(self):
                if self._v is None:
                    self._v = self.load()
                return self._v
            def load(self):
                return first() if MODE else second()
        MODE = 1
        def first():
            return 1
        def second():
            return 2
        """
    t = "import m, pytest\n%sdef test_1(monkeypatch%s):\n    monkeypatch.setattr(m, 'MODE', 0)\n    assert %s.get()\ndef test_2(%s):\n    assert %s.get()\n"
    r = repo({"m.py": m, "test_own.py": t % ("", "", "m.C()", "", "m.C()"),
              "sub/test_s.py": t % ("@pytest.fixture(scope='module')\ndef c():\n    return m.C()\n", ", c", "c", "c", "c")})
    r.record("test_own.py")
    r.write({"m.py": m.replace("return 2", "return 3")})
    assert r.plan() == {"test_2"}
    r.write({"m.py": m})
    r.record("sub/test_s.py")
    r.write({"m.py": m.replace("return 2", "return 3")})
    skip = {s for s in r.plan() and r.full["skip"]}
    assert "sub/test_s.py::test_2" not in skip


def test_functions_run_while_a_module_is_imported(repo):
    r = repo({"cfg.py": "import json\ndef load():\n    return helper()\ndef helper():\n    return json.load(open('c.json'))\nX = load()\n", "c.json": "5",
              "conftest.py": "import cfg\n", "low.py": "def make():\n    return 1\nV = make()\n", "hook/conftest.py":
              "import low\ndef pytest_configure(config):\n    pass\ndef pytest_collection_modifyitems(items):\n    mark()\ndef mark():\n    low.W = 1\n",
              "test_a.py": "import cfg, low\ndef test_a():\n    assert cfg.X == 5 and low.V == 1\n", "test_b.py": "import low\ndef test_b():\n    assert low.V == 1\n",
              "test_c.py": "def test_c():\n    pass\n"})
    r.record()
    assert r.plan() == {"test_a", "test_b", "test_c"}
    r.write({"low.py": "def make():\n    return 2\nV = make()\n"})
    assert r.plan() == {"test_c"}
    r.git("checkout", "-q", ".")
    r.write({"hook/conftest.py": open(os.path.join(r.d, "hook/conftest.py")).read().replace("low.W = 1", "low.W = 2")})
    assert r.plan() == set()           # its collection hook sees every test of the session
    r.git("checkout", "-q", ".")
    r.write({"cfg.py": "import json\ndef load():\n    return helper()\ndef helper():\n    return 6\nX = load()\n"})
    assert "test_a" not in r.plan()
    r.git("checkout", "-q", ".")
    r.write({"c.json": "6"})
    assert "test_a" not in r.plan()


def test_state_filled_by_a_called_function(repo):
    r = repo({"m.py": "R = {}\ndef load():\n    R.update(a=value())\ndef value():\n    return 1\ndef get():\n    if not R:\n        load()\n    return R['a']\n",
              "test_m.py": "import m\ndef test_1():\n    assert m.get() == 1\ndef test_2():\n    assert m.get() == 1\n"})
    r.record()
    r.write({"m.py": "R = {}\ndef load():\n    R.update(a=value())\ndef value():\n    return 2\ndef get():\n    if not R:\n        load()\n    return R['a']\n"})
    assert r.plan() == set()


def test_which_functions_count_as_caches():
    sys.path.insert(0, TOOL)
    from dyetb.ti.units import FileUnits
    got = FileUnits(textwrap.dedent("""
        SEEN = {}
        class A:
            table = {}
            def __init__(self, x, store):
                self.x = x
                self.store = store
                self.y = None
                if self.x is None:
                    self.x = build()
            def rebind(self):
                if self.x is None:
                    self.x = build()
            def shared_table(self, k):
                if k not in self.table:
                    self.table[k] = build()
            def passed_in(self, k):
                if k not in self.store:
                    self.store[k] = build()
        def outer(k):
            if k not in SEEN:
                SEEN[k] = build()
        def param(cache, k):
            if k not in cache:
                cache[k] = build()
        def no_work(scope):
            if "a" not in scope:
                scope["a"] = 1
        def alias(self, k):
            d = self.cache
            if k not in d:
                d[k] = build()
        def helper():
            out = []
            def flush():
                if out:
                    out.append(build())
            flush()
        def memoize(f):
            seen = {}
            def inner(k):
                if k not in seen:
                    seen[k] = f(k)
            return inner
        def node():
            n = Node()
            if n.x is None:
                n.x = build()
        def local():
            d = {}
            if 1 not in d:
                d[1] = build()
        """).encode()).lazy()
    assert got == {"A.rebind": "A", "A.shared_table": None, "A.passed_in": None, "outer": None, "param": None, "alias": None, "memoize": None}


def test_a_conftest_hook_counts_for_every_test(repo):
    r = repo({"conftest.py": "import m\ndef pytest_configure(config):\n    m.start()\n", "m.py": "S = []\ndef start():\n    S.append(value())\ndef value():\n    return 1\n",
              "test_m.py": "import m\ndef test_1():\n    assert m.S == [1]\n"})
    r.record()
    assert r.plan() == {"test_1"}
    r.write({"m.py": "S = []\ndef start():\n    S.append(value())\ndef value():\n    return 2\n"})
    assert r.plan() == set()


def test_parsed_files_are_kept_between_runs(repo):
    """The records are the same with and without the parse cache, also when the cache is broken or by other rules."""
    m = "import functools\nfrom q import V\nclass B:\n    pass\nclass C(B):\n    def __init__(self):\n        self.c = {}\n    def get(self, k):\n        if k not in self.c:\n" \
        "            self.c[k] = work(k)\n        return self.c[k]\ndef work(k):\n    return k + V\n@functools.lru_cache\ndef memo():\n    return work(1)\nS = C()\n"
    r = repo({"m.py": m, "q.py": "V = 1\n", "same.py": "V = 1\n", "test_m.py":
              "import m, same\ndef test_1():\n    assert m.S.get(1) == 2 and m.memo() == 2\ndef test_2():\n    assert m.S.get(1) == 2 and m.memo() == 2\n"})
    cache = os.path.join(r.d, ".dyetb/cache")

    def lines():
        r.cli("record", "--out", ".dyetb/one", "--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")
        d = os.path.join(r.d, ".dyetb/one")
        f, = os.listdir(d)
        with open(os.path.join(d, f)) as fh:
            raw = [json.loads(ln) for ln in fh]
        os.unlink(os.path.join(d, f))
        assert raw[-1]["error"] is None
        by = lambda k: [x for x in raw if x["k"] == k]  # noqa: E731
        files = {x["i"]: (x["p"], x["b"]) for x in by("file")}
        units = {x["i"]: (*files[x["f"]], x["n"], x["h"]) for x in by("unit")}
        sets = {x["i"]: sorted(units[sum(x["u"][:i + 1])] for i in range(len(x["u"]))) for x in by("set")}
        ctx = {x["i"]: (x["n"], sets[x["s"]], x["x"], sorted(units[u] for u in x["z"])) for x in by("ctx")}
        return {"tests": {x["n"]: (x["o"], ctx[x["c"]], x["w"]) for x in by("test")}, "wide": sorted(c for c in ctx.values() if c[0]),
                "fills": sorted((units[x["u"]], sets[x["s"]]) for x in by("fill")), "mods": {x["f"]: sets[x["s"]] for x in by("mods")}}
    cold = lines()
    name, = os.listdir(cache)
    path = os.path.join(cache, name)
    kept = open(path).read()
    assert len(cold["fills"]) == 2 and "test_m.py" not in kept      # by content, not by path
    assert lines() == cold and open(path).read() == kept
    for bad in ("{", "[]", '{"stamp": 1, "files": {}}', kept.replace('"stamp":"', '"stamp":"x'), json.dumps({**json.loads(kept), "files": {k: [1] for k in json.loads(kept)["files"]}})):
        with open(path, "w") as fh:
            fh.write(bad)
        assert lines() == cold
    assert json.loads(open(path).read()) == json.loads(kept)
    r.write({"q.py": "V = 2 - 1\n"})
    r.record()
    assert r.plan() == {"test_1", "test_2"}
    r.write({"m.py": m.replace("k + V", "V + k")})
    assert r.plan() == set()


def test_an_import_depends_only_on_what_ran_before_it_ended(repo):
    """conf() is memoized and called at import and by a test that starts a process: that must not reach the other tests."""
    r = repo({"m.py": "import functools, subprocess, sys\n@functools.lru_cache\ndef conf(k=1):\n    return pick(k)\ndef pick(k):\n    if k == 2:\n        child()\n        return late()\n"
              "    return early()\ndef early():\n    return 1\ndef late():\n    return 2\ndef child():\n    subprocess.run([sys.executable, '-c', ''], check=True)\nX = conf()\n",
              "test_m.py": "import m\ndef test_1():\n    assert m.X == 1\ndef test_2():\n    assert m.conf(2) == 2\ndef test_3():\n    assert m.X == 1\n"})
    r.record()
    assert r.plan() == {"test_1", "test_3"}
    src = open(os.path.join(r.d, "m.py")).read()
    r.write({"m.py": src.replace("return 2", "return 1 + 1")})
    assert r.plan() == {"test_1", "test_3"}
    r.write({"m.py": src.replace("return 1\ndef late", "return 3\ndef late")})
    assert r.plan() == set()


def test_a_test_may_take_away_what_the_recorder_uses(repo):
    """Outcomes are those of a plain run whatever a test replaces, and a test that broke the recorder's view always runs."""
    r = repo({"m.py": "def f():\n    return 1\ndef g():\n    return 2\ndef h():\n    return 3\n", "test_m.py": """
        import os, sys, time, m
        def test_frame(monkeypatch):
            monkeypatch.delattr(sys, "_getframe")
            assert m.f() == 1
        def test_clock(monkeypatch):
            monkeypatch.setattr(time, "perf_counter", None)
            assert m.g() == 2
        def test_path(monkeypatch):
            def no(*a, **k):
                raise RuntimeError
            for n in ("realpath", "relpath"):
                monkeypatch.setattr(os.path, n, no)
            import late
            assert late.V == 1 and m.h() == 3
        def test_after():
            import late
            assert late.V == 1 and m.h() == 3
        """, "late.py": "V = 1\n"})
    p = r.cli("record", "--", sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")
    assert "4 passed" in p.stdout
    r.cli("merge", ".dyetb/records")
    assert r.plan() >= {"test_clock", "test_after"}
    r.write({"m.py": "def f():\n    return 9\ndef g():\n    return 2\ndef h():\n    return 9\n"})
    assert r.plan() == {"test_clock"}


def test_a_library_that_starts_a_process_when_imported(repo, tmp_path):
    lib = tmp_path / "site-packages"
    lib.mkdir()
    (lib / "somelib.py").write_text("import subprocess, sys\ndef go():\n    subprocess.run([sys.executable, '-c', ''], check=True)\ngo()\n")
    r = repo({"m.py": "import somelib\n", "own.py": "import somelib\nsomelib.go()\n", "test_a.py": "import m\ndef test_a():\n    pass\n",
              "test_b.py": "import own\ndef test_b():\n    pass\n", "test_c.py": "import somelib\ndef test_c():\n    somelib.go()\n"})
    r.record(env={"PYTHONPATH": TOOL + os.pathsep + str(lib)})
    assert r.plan(env={"PYTHONPATH": TOOL + os.pathsep + str(lib)}) == {"test_a"}


def test_imports_inside_functions_count_for_the_tests_that_run_them(repo):
    r = repo({"conftest.py": "import core\n", "core.py": "def load():\n    import plug\n    return plug.name()\ndef other():\n    import importlib\n    return importlib.import_module('dyn').V\n",
              "plug.py": "import deep\nKIND = make = 'a'\ndef name():\n    return KIND + deep.tail()\n", "deep.py": "def tail():\n    from last import END\n    return END\n",
              "last.py": "def build():\n    return 'z'\nEND = build()\n", "dyn.py": "V = 1\n", "test_a.py": """
        import core
        def test_load():
            assert core.load() == "az"
        def test_load_again():
            assert core.load() == "az"
        def test_other():
            assert core.other() == 1
        def test_none():
            pass
        """})
    for model in ("module", "names"):
        r.record()
        assert r.plan("select", "--model", model) == {"test_load", "test_load_again", "test_other", "test_none"}
        for f, new, skip in (("plug.py", "import deep\nprint()\nKIND = make = 'a'\ndef name():\n    return KIND + deep.tail()\n", {"test_other", "test_none"}),
                             ("last.py", "def build():\n    return 'y'\nEND = build()\n", {"test_other", "test_none"}),
                             ("dyn.py", "print()\nV = 1\n", {"test_load", "test_load_again", "test_none"})):
            r.write({f: new})
            assert r.plan("select", "--model", model) == skip, (model, f)
            r.git("checkout", "-q", ".")


def test_calls_that_only_make_a_value(repo):
    """A changed table built by the standard library or from the file's own plain dataclass counts for its users alone."""
    a = "import ipaddress\nfrom dataclasses import dataclass\n@dataclass(frozen=True)\nclass Row:\n    n: int\nNETS = [ipaddress.ip_network('10.0.0.0/8')]\nROWS = (Row(1),)\ndef nets():\n    return len(NETS)\ndef rows():\n    return ROWS[0].n\n"
    r = repo({"t.py": a, "test_t.py": "import t\ndef test_nets():\n    assert t.nets() == 1\ndef test_rows():\n    assert t.rows() == 1\ndef test_none():\n    pass\n"})
    r.record()
    for old, new, skip in (("10.0.0.0/8')", "10.0.0.0/8'), ipaddress.ip_network('::1/128')", {"test_rows", "test_none"}), ("Row(1)", "Row(2)", {"test_nets", "test_none"}),
                           ("    n: int\n", "    n: int\n    def __post_init__(self):\n        print()\n", set())):
        assert old in a
        r.write({"t.py": a.replace(old, new)})
        got = r.plan()
        assert got == skip or (not skip and "test_rows" not in got), (new, got)
