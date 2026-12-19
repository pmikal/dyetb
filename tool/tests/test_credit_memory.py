"""_credit_importers keeps one frozenset of users per module, shared by its credited lines, instead of a
copy per line: on a large repo the copies took gigabytes (a module imported by most test files gives most
tests to each of its lines a test runs). The result is the same as before."""
from dyetb.check import _credit_importers
from dyetb.mutants import FileModel

SRC = "A = 1\nB = 2\nC = 3\n\n\ndef f():\n    return A\n"


class Graph:
    def __init__(self, importers):
        self.importers = importers

    def top_importers(self, rel):
        return self.importers


def run(lines):
    clean = {"tests/test_a.py::t%d" % i: {} for i in range(3)}
    clean.update({"tests/test_b.py::t%d" % i: {} for i in range(2)})
    clean["tests/test_c.py::t0"] = {}
    credit = {}
    _credit_importers(lines, {"pkg/m.py": FileModel("pkg/m.py", SRC)}, Graph({"tests/test_a.py", "tests/test_b.py"}),
                      clean, credit)
    return credit


def test_same_result_shared_sets():
    own = {"tests/test_c.py::t0"}
    lines = {"pkg/m.py": {1: {"tests/test_a.py::t0"}, 2: own, 7: {"tests/test_a.py::t1"}}}
    credit = run(lines)
    users = {"tests/test_a.py::t0", "tests/test_a.py::t1", "tests/test_a.py::t2",
             "tests/test_b.py::t0", "tests/test_b.py::t1"}
    per = lines["pkg/m.py"]
    assert per[1] == users and per[2] == users | own and per[7] == {"tests/test_a.py::t1"}   # 7 is in f: not credited
    assert credit == {"pkg/m.py": {1: users, 2: users}}
    # one object for the module: the credit's lines and the map line whose tests it covers share it
    assert credit["pkg/m.py"][1] is credit["pkg/m.py"][2] is per[1]
    assert isinstance(per[1], frozenset)
    # a line with tests from elsewhere gets a set of its own; the set it had is not changed in place
    assert per[2] is not per[1] and own == {"tests/test_c.py::t0"}


def test_line_no_test_runs_stays_import_only():
    lines = {"pkg/m.py": {1: {"tests/test_a.py::t0"}}}
    run(lines)
    assert set(lines["pkg/m.py"]) == {1}
