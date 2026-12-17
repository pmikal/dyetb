"""The statement index (mutants.FileModel._stmt_index) gives the same statement for every line as one walk of
the tree per line did; and the budget check in screening setup ends screening as incomplete, never by raising."""
import ast
import time

from dyetb import check
from dyetb.mutants import COMPOUND, FileModel

SRC = '''import os; import sys
X = {
    "a": 1,
    "b": [2,
          3],
}


@decorator(
    arg=1)
def f(a,
      b=2):
    """doc"""
    if a: return b
    elif b:
        x = 1; y = 2
    else:
        pass
    for i in range(3): print(i)
    while False:
        break
    else:
        z = (1 +
             2)
    try:
        g()
    except ValueError as e:
        raise
    else:
        pass
    finally:
        h()
    with open(a) as fh, open(b) as gh: fh.read()

    def inner():
        return lambda q: q
    return inner


class C(Base,
        metaclass=M):
    attr = 1

    @property
    def p(self): return 1

    async def q(self):
        async with x: await y
        async for i in z: pass


match command:
    case [x, y]:
        print(x)
    case _:
        pass
'''


def old_stmt_at(m, line):
    best = None
    for n in ast.walk(m.tree):
        if isinstance(n, ast.stmt) and n.lineno <= line <= n.end_lineno:
            if isinstance(n, COMPOUND + (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(n, "body", None) or []
                if body and line >= body[0].lineno:
                    continue
            if best is None or n.lineno >= best.lineno:
                best = n
    return best


def test_index_matches_one_walk_per_line():
    m = FileModel("x.py", SRC)
    for ln in range(0, len(SRC.splitlines()) + 3):
        assert m.stmt_at(ln) is old_stmt_at(m, ln), ln


def test_screening_setup_budget_ends_incomplete():
    class XC:
        on = True

        def screened_ok(self, t):
            return False

    class Cache:
        xc = XC()
        from_xc = set()

    c = Cache()
    ok, aside, first = check.screen_tests(None, ["tests/test_a.py::t%d" % i for i in range(3)], {}, [], {},
                                          time.perf_counter() - 1, c, None)
    assert ok is False and aside == {} and first == {}
    assert c.budget_ended_in == "screening: looking up earlier screening results"
