"""`dyetb check` with an index of recorded runs, on small repos made to break it. The rule under test: an index may make a
detection earlier; it may never turn into one, and never make a surviving break look better checked than it was."""
import glob
import json
import os
import sqlite3
import sys

import pytest
from test_ti_layer import TOOL, Repo

sys.path.insert(0, str(TOOL))      # some tests here import dyetb themselves

pytestmark = pytest.mark.skipif(sys.version_info < (3, 12), reason="records through sys.monitoring")
SRC = """
    def price(n, unit):
        total = n * unit
        if n > 10:
            total = total - 5
        return total
    def label(n):
        n = n + 1
        return n
    def idle(n):
        n = n * 3
        return n
    """
TESTS = """
    from shop import cart
    def test_price():
        assert cart.price(2, 3) == 6
    def test_discount():
        assert cart.price(20, 1) == 15
    def test_weak():
        cart.label(1)
    """
SHOP = {"shop/__init__.py": "", "shop/cart.py": SRC, "tests/test_cart.py": TESTS}


class Shop(Repo):
    def check(self, *a, ok=(0, 1), env=None, base="HEAD~1"):
        f = os.path.join(self.d, ".dyetb", "check.json")
        self.out = self.cli("check", "--base", base, "--quiet", "--jobs", "1", "--json", f, *a, ok=ok, env=env).stdout
        with open(f) as fh:
            self.rep = json.load(fh)
        self.cls = {v["line"]: v["class"] for v in self.rep["verdicts"]}
        return self.rep

    def status(self):
        return {x["line"]: x["status"] for x in self.rep["breaks"]}

    def db(self, q, *a):
        with sqlite3.connect(os.path.join(self.d, ".dyetb/index.sqlite")) as db:
            return db.execute(q, a).fetchall()


@pytest.fixture
def shop(tmp_path):
    def make(files=SHOP, added=None):
        """A repo whose last commit adds `added` (default: all of shop/cart.py is new)."""
        src = {k: v for k, v in files.items() if k not in (added or ("shop/cart.py",))}
        r = Shop(tmp_path, src)
        r.write(files)
        r.commit()
        return r
    return make


def line(r, path, text):
    with open(os.path.join(r.d, path)) as fh:
        return next(i for i, ln in enumerate(fh, 1) if text in ln)


def test_no_index_is_as_before_and_every_result_has_a_class(shop):
    r = shop()
    rep = r.check()
    c = lambda t: r.cls[line(r, "shop/cart.py", t)]        # noqa: E731
    assert rep["index"]["mode"] == "none" and "Index:" not in r.out
    assert c("n * unit") == "detected_by_existing" and c("total - 5") == "detected_by_existing"
    assert c("n + 1") == "survived_subset" and c("n * 3") == "uncovered"
    assert "no proof that no" in r.out
    assert not os.path.exists(os.path.join(r.d, ".dyetb/records"))


def test_the_same_verdicts_with_a_current_index_which_alone_can_complete_a_survivor(shop):
    r = shop()
    r.check()
    without = r.status()
    r.record()
    rep = r.check("--no-cache")
    assert rep["index"]["mode"] == "current", rep["index"]
    assert r.status() == without
    assert r.cls[line(r, "shop/cart.py", "n + 1")] == "survived_complete"
    assert r.cls[line(r, "shop/cart.py", "n * 3")] == "uncovered"
    x = next(x for x in rep["breaks"] if x["status"] == "survived")
    assert x["certain"] and x["cannot_rule_out"] == 1
    assert rep["index"]["early"]["detected"] >= 2
    r.check("--no-index")
    assert rep["index"]["mode"] == "current" and r.rep["classes"]["survived_complete"] == 0


@pytest.mark.parametrize("index", [False, True])
def test_a_break_that_stops_a_test_file_from_being_imported_is_detected(shop, index):
    """pytest -x ends at that file and runs nothing: that was reported as "all tests still passed"."""
    r = shop({**SHOP, "tests/test_imp.py": "from shop import cart\nif cart.label(1) != 2:\n    raise ValueError\ndef test_x():\n    pass\n"})
    if index:
        r.record()
    r.check("--no-cache")
    assert r.cls[line(r, "shop/cart.py", "n + 1")] == "detected_by_existing", r.rep["verdicts"]


def test_index_of_an_older_version_only_orders(shop):
    r = shop()
    r.record()
    r.write({"shop/cart.py": SRC.replace("total - 5", "total - 4").replace("n + 1", "n + 2"),
             "tests/test_cart.py": TESTS.replace("== 15", "== 16")})
    r.commit()
    rep = r.check()
    assert rep["index"]["mode"] == "partial" and "changed since it was recorded" in rep["index"]["why"][0]
    assert r.cls == {line(r, "shop/cart.py", "total - 4"): "detected_by_existing", line(r, "shop/cart.py", "n + 2"): "survived_subset"}
    assert next(x for x in rep["breaks"] if x["status"] == "caught")["by_index"]


def test_renamed_test_is_neither_a_catch_nor_an_error(shop):
    """pytest cannot collect the old name; a run that asks for it would look like a detection."""
    r = shop()
    r.record()
    r.write({"tests/test_cart.py": TESTS.replace("test_price", "test_cost").replace("test_weak", "test_feeble").replace("test_discount", "test_rebate")})
    r.commit()
    rep = r.check(base="HEAD~2")
    assert rep["index"]["mode"] == "partial" and rep["index"]["early"]["detected"] == 0
    assert r.cls[line(r, "shop/cart.py", "n + 1")] == "survived_subset"
    assert not any(k.startswith("<not collected") for x in rep["breaks"] for k in x["caught_by"])


def test_index_says_a_test_covers_what_it_no_longer_runs(shop):
    r = shop()
    r.record()
    r.write({"tests/test_cart.py": TESTS.replace("assert cart.price(2, 3) == 6", "assert True").replace("assert cart.price(20, 1) == 15", "assert True")})
    r.commit()
    r.check(base="HEAD~2")
    assert r.cls[line(r, "shop/cart.py", "n * unit")] == "uncovered" and r.rep["index"]["early"]["detected"] == 0


def test_detecting_test_that_is_not_in_the_index(shop):
    r = shop()
    r.record()
    r.write({"tests/test_new.py": "from shop import cart\ndef test_label():\n    assert cart.label(1) == 2\n"})
    r.commit()
    rep = r.check(base="HEAD~2")
    assert rep["index"]["mode"] == "partial" and "not in it" in rep["index"]["why"][0]
    assert r.cls[line(r, "shop/cart.py", "n + 1")] == "detected_by_existing"


FLAKY = """
    import os
    from shop import cart
    def test_label():
        p = os.environ["COUNT"]
        n = len(open(p).read()) if os.path.exists(p) else 0
        with open(p, "a") as fh:
            fh.write("x")
        assert cart.label(1) == 2 and n not in BAD
    """


@pytest.mark.parametrize("bad", [(3,), (5,), (6,), (7,)])
def test_flaky_detector_never_settles_a_break(shop, tmp_path, bad):
    """It passes when recorded, detects, and then fails once on unchanged code, at any point of its confirmation."""
    r = shop({**SHOP, "tests/test_f.py": FLAKY.replace("BAD", str(bad))})
    env = {"COUNT": str(tmp_path / "count")}
    r.record(env=env)
    rep = r.check("--no-cache", "--no-fork", env=env, ok=(1, 4))      # runs: 0 recorded, 1 coverage, 2 break, 3 clean, 4 break, 5-7 screening
    ln = line(r, "shop/cart.py", "n + 1")
    assert "tests/test_f.py::test_label" in rep["set_aside"], rep["index"]
    assert r.cls[ln] in ("flaky_or_invalid", "survived_subset"), (r.cls[ln], rep["index"])
    assert r.cls[line(r, "shop/cart.py", "n * unit")] == "detected_by_existing"
    assert rep["budget"]["breaks_tried"] <= rep["budget"]["breaks_possible"]


def test_budget_ends_midway(shop):
    """What the index settled stands, the rest is inconclusive, and the exit is not a pass."""
    r = shop({**SHOP, "tests/test_slow.py": "import time\nfrom shop import cart\ndef test_slow():\n    time.sleep(200)\n    assert cart.label(1) == 2\n"})
    r.cli("record", "--", sys.executable, "-m", "pytest", "-q", "tests/test_cart.py")
    r.cli("merge", ".dyetb/records")
    rep = r.check("--budget", "75s", "--map-share", "100", ok=(1, 3))
    assert r.cls[line(r, "shop/cart.py", "n * unit")] == "detected_by_existing", (rep["index"], rep["timing"], r.out)
    x = r.cls[line(r, "shop/cart.py", "n + 1")]
    assert x == "inconclusive" or (x == "survived_subset" and next(b for b in rep["breaks"] if b["status"] == "survived")["checked_against"]), x
    assert rep["classes"]["survived_complete"] == 0


def test_interrupted_recording_is_never_current(shop):
    r = shop()
    r.record(merge=False)
    f = glob.glob(os.path.join(r.d, ".dyetb/records/*/*.jsonl"))[0]
    with open(f) as fh:
        cut = [x for x in fh if '"k":"end"' not in x and '"k":"mods"' not in x and '"process"' not in x]
    os.unlink(f)
    with open(f + ".part", "w") as fh:
        fh.write("".join(cut))
    r.cli("merge", ".dyetb/records")
    rep = r.check()
    assert rep["index"]["mode"] == "partial" and rep["classes"]["survived_complete"] == 0 and rep["index"]["early"]["detected"] >= 2


def test_index_from_another_tree_and_a_broken_one(shop, tmp_path):
    r = shop()
    r.record()
    os.makedirs(tmp_path / "other")
    o = Shop(tmp_path / "other", {"x.py": "def f():\n    return 1\n", "test_x.py": "import x\ndef test_f():\n    assert x.f()\n"})
    o.record()
    rep = r.check("--index", os.path.join(o.d, ".dyetb/index.sqlite"))
    assert rep["index"]["mode"] == "partial" and rep["index"]["early"]["tests_tried"] == 0 and rep["classes"]["survived_complete"] == 0
    r.write({"junk.sqlite": "not a database, but long enough to look at" * 5})
    rep = r.check("--index", "junk.sqlite")
    assert rep["index"]["mode"] == "none" and "Index: not used" in r.out and rep["classes"]["detected_by_existing"] == 3


def test_uncommitted_recording_is_not_current(shop):
    r = shop()
    r.write({"shop/other.py": "X = 1\n"})
    r.record()
    assert "uncommitted" in r.check()["index"]["why"][0]


IMPORTED = {"app/__init__.py": "", "app/cfg.py": """
    import functools
    def load(n=4):
        n = n + 1       # load
        return n
    X = load()
    STORE = {}
    def get():
        if not STORE:
            fill()
        return STORE["a"]
    def fill():
        STORE.update(a=1)
    @functools.lru_cache
    def outer():
        return inner()
    @functools.lru_cache
    def inner():
        return deep(1)
    def deep(n):
        n = n + 1
        return n
    def show():
        return outer()
    """, "conftest.py": "import app.cfg\n",
            "test_a.py": "from app import cfg\ndef test_calls():\n    cfg.load()\ndef test_first():\n    assert cfg.get()\ndef test_second():\n    assert cfg.get() == 1\n",
            "test_b.py": "from app import cfg\ndef test_value():\n    assert cfg.X == 5\n",
            "test_c.py": "from app import cfg\ndef test_one():\n    cfg.show()\ndef test_two():\n    assert cfg.show() == 2\n"}


def test_tests_that_saw_a_result_and_not_the_code(shop):
    """load() ran at the import by conftest.py, fill() in the first test that asked: the recording credits neither to the
    tests that would notice. They must be run before a survivor may be called complete; here they detect the breaks."""
    r = shop(IMPORTED, added=("app/cfg.py",))
    r.record()
    rep = r.check("--no-cache")
    assert rep["index"]["mode"] == "current", rep["index"]
    for text in ("# load", "STORE.update"):
        assert r.cls[line(r, "app/cfg.py", text)] == "detected_by_existing", (text, rep["verdicts"])


def test_required_tests_cover_import_and_shared_state(shop):
    from dyetb.ti.breaks import Evidence
    r = shop(IMPORTED, added=("app/cfg.py",))
    r.record()
    ev = Evidence(os.path.join(r.d, ".dyetb/index.sqlite"), r.d)
    ev.settle([n for n, in r.db("SELECT n FROM test")], {}, ["app/cfg.py"])
    assert ev.mode == "current", ev.why
    assert "test_b.py::test_value" in ev.required("app/cfg.py", "load")[0]
    assert {"test_c.py::test_one", "test_c.py::test_two"} <= ev.required("app/cfg.py", "deep")[0]
    assert {"test_a.py::test_first", "test_a.py::test_second"} <= ev.required("app/cfg.py", "fill")[0]
    assert ev.required("app/cfg.py", "<module>")[0] is None and ev.required("app/cfg.py", "nothing")[0] is None


def test_subprocess_test_is_never_ruled_out(shop):
    r = shop({**SHOP, "tests/test_sub.py": "import subprocess, sys\ndef test_sub():\n    subprocess.run([sys.executable, '-c', "
              "'from shop import cart; assert cart.label(1) == 2'], check=True)\n"})
    r.record()
    rep = r.check("--no-cache")
    assert rep["index"]["mode"] == "current" and r.cls[line(r, "shop/cart.py", "n + 1")] == "detected_by_existing"


def test_evidence_is_merged_once_orders_the_next_check_and_is_reported(shop):
    many = "".join("    def f%d(n):\n        n = n + %d\n        return n\n" % (i, i + 1) for i in range(12))
    ts = "from shop import cart\ndef test_runs():\n    " + "\n    ".join("cart.f%d(1)" % i for i in range(12)) + \
         "\ndef test_a():\n    assert [f(1) for f in (%s)] == [%s]\n" % (", ".join("cart.f%d" % i for i in range(10)), ", ".join(str(2 + i) for i in range(10)))
    r = shop({"shop/__init__.py": "", "shop/cart.py": many, "tests/test_cart.py": ts, "tests/test_same.py": ts.replace("test_runs", "test_runs_too").replace("test_a", "test_b")})
    assert "Not enough evidence" in (r.record() and r.cli("report").stdout)
    r.check("--all-tests")
    f = r.rep["index"]["evidence"]
    assert "n = n" not in open(f).read()
    m = json.loads(r.cli("merge", ".dyetb/records", "--json").stdout)
    assert sum(x.get("breaks", 0) for x in m["files"]) == 12
    before = r.db("SELECT count(*), sum(ev), sum(det) FROM brk")
    assert json.loads(r.cli("merge", ".dyetb/records", "--json").stdout)["counts"]["duplicate"] == 2 and before == r.db("SELECT count(*), sum(ev), sum(det) FROM brk")
    d = json.loads(r.cli("report", "--json").stdout)
    assert {x["test"] for x in d["no_detection"]} == {"tests/test_cart.py::test_runs", "tests/test_same.py::test_runs_too"}
    assert all(x["breaks_run_against"] == 12 for x in d["no_detection"])
    assert [x["tests"] for x in d["identical_detection"]] == [["tests/test_cart.py::test_a", "tests/test_same.py::test_b"]] and not d["unique_detection"]
    assert {w["function"] for w in d["weak_protection"]} == {"f10", "f11"}
    from dyetb.ti.breaks import Evidence
    ev = Evidence(os.path.join(r.d, ".dyetb/index.sqlite"), r.d)
    ev.settle([n for n, in r.db("SELECT n FROM test")], {}, [])
    assert ev.likely({("shop/cart.py", "f0")})[("shop/cart.py", "f0")][0].split("::")[1] in ("test_a", "test_b")
    r.cli("merge", ".dyetb/records", "--max-age-days", "0.0000001")
    assert r.db("SELECT (SELECT count(*) FROM brk), (SELECT count(*) FROM bset), (SELECT count(*) FROM btest)") == [(0, 0, 0)]


def test_a_break_some_tests_never_ran_against_names_no_unique_detector(tmp_path):
    from dyetb.ti import breaks, effect
    from dyetb.ti.index import Index
    rows = [{"id": "b%d" % i, "file": "a.py", "line": i, "unit": "f", "hash": "h", "operator": "SBR", "class": "detected_by_existing",
             "passed": ["t::x"], "detected": ["t::a"], "not_run": i % 2} for i in range(12)]
    f = breaks.write(str(tmp_path), "check", str(tmp_path), rows, stop_first=False)
    ix = Index(str(tmp_path / "i.sqlite"), create=True)
    ix.merge_file(f)
    d = effect.report(ix)
    assert [len(x["unique_breaks"]) for x in d["unique_detection"]] == [6] and d["evidence"]["breaks_run_against_all_tests"] == 6


def test_truncated_evidence_is_replaced_by_the_whole(shop):
    r = shop()
    r.record()
    r.check()
    f = r.rep["index"]["evidence"]
    whole = open(f).read()
    open(f, "w").write("\n".join(whole.splitlines()[:-2]) + "\n{\"k\":\"b")
    r.cli("merge", ".dyetb/records")
    assert r.db("SELECT complete FROM brun") == [(0,)]
    open(f, "w").write(whole)
    r.cli("merge", ".dyetb/records")
    assert r.db("SELECT complete FROM brun") == [(1,)] and r.db("SELECT count(*) FROM brk")[0][0] == len(r.rep["verdicts"])


def test_an_index_without_the_new_tables_still_works(shop):
    r = shop()
    r.record()
    with sqlite3.connect(os.path.join(r.d, ".dyetb/index.sqlite")) as db:
        for t in ("ran", "outside", "brun", "brk", "bset", "btest", "baside"):
            db.execute("DROP TABLE %s" % t)
    rep = r.check("--no-cache")
    assert rep["index"]["mode"] == "partial" and "older dyetb" in rep["index"]["why"][0] and rep["index"]["early"]["detected"] >= 2
    assert "Not enough evidence" in r.cli("report").stdout
    r.cli("merge", ".dyetb/records")
    assert r.db("SELECT count(*) FROM brk")[0][0] > 0


def test_verify_says_detected_by_proposed(shop):
    r = shop()
    r.record()
    r.check("--tasks", ".dyetb/tasks")
    x = r.rep["findings"][0]
    r.write({"tests/test_mine.py": "from shop import cart\ndef test_l():\n    assert cart.label(1) == 2\n"})
    r.cli("verify", x["id"], "tests/test_mine.py", "--json", ".dyetb/v.json")
    assert json.load(open(os.path.join(r.d, ".dyetb/v.json")))["results"][0]["class"] == "detected_by_proposed"
    r.cli("merge", ".dyetb/records")
    assert ("detected_by_proposed",) in r.db("SELECT cls FROM brk")
    r.write({"tests/test_mine.py": "from shop import cart\ndef test_l():\n    cart.label(1)\n"})
    r.cli("verify", x["id"], "tests/test_mine.py", "--json", ".dyetb/v.json", ok=(1,))
    assert json.load(open(os.path.join(r.d, ".dyetb/v.json")))["results"][0]["class"] == "survived_subset"


def test_order_takes_functions_in_turn_and_settings_last():
    from dyetb.mutants import FileModel
    from dyetb.ti.breaks import order
    m = FileModel("a.py", "def f(a, b):\n    x = a + b\n    y = a - b\n    timeout = a * b\n    return x, y, timeout\ndef g(a):\n    z = a + 1\n    return z\n")
    items = [(m.break_for_line(n, None)[0], m.stmt_at(n), n) for n in (2, 3, 4, 7)]
    got = [x[2] for x in order(items, {}, lambda x: 1.0)]
    assert got[3] == 4 and {got[0], got[1]} > {7} and got[:2] != [2, 3]


assert TOOL


def test_running_a_function_is_told_apart_from_depending_on_what_it_filled(shop):
    """fill() ran in the first test that asked for its result. The second depends on it, and `check --tests` must not say it runs it."""
    from dyetb import scoped
    from dyetb.ti.breaks import Evidence
    r = shop(IMPORTED, added=("app/cfg.py",))
    r.record()
    path, at = os.path.join(r.d, ".dyetb/index.sqlite"), line(r, "app/cfg.py", "STORE.update")
    say = lambda rel="app/cfg.py", ln=at: scoped.others(Evidence(path, r.d), rel, ln, set(), r.d)      # noqa: E731
    o = say()
    assert (o["count"], o["may"], o["tests"]) == (1, 1, ["test_a.py::test_first"]), o
    assert "1 run `fill`" in scoped.others_text(o) and "1 other test may depend on it" in scoped.others_text(o)
    r.cli("record", "--out", ".dyetb/again", "--", sys.executable, "-m", "pytest", "-q", "test_a.py::test_second")
    r.cli("merge", ".dyetb/again")
    assert say()["tests"] == ["test_a.py::test_first", "test_a.py::test_second"], "alone, the second fills it itself"
    from dyetb.ti.index import Index
    Index(path, create=True).compact()
    assert say()["count"] == 2, "compacting keeps it"
    r.write({"app/late.py": "def late(n):\n    n = n + 1\n    return n\n"})
    assert not say("app/late.py", 2)["file_known"] and "another copy" in scoped.others_text(say("app/late.py", 2))
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE ran")
    o = say()
    assert o["count"] is None and o["may"] == 2 and "does not say which" in scoped.others_text(o)
