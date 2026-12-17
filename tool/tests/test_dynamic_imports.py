"""Imports by name in the import graph (imports._dynamic): names read from the source become ordinary edges;
the others are recorded as unresolved, with the package prefix when one is known."""
import textwrap

from dyetb.imports import ImportGraph, _specs


def graph(tmp_path, files):
    for rel, src in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(src))
    return ImportGraph(str(tmp_path), [""])


PKG = {"pkg/a.py": "", "pkg/b.py": "", "pkg/c.py": "", "other/x.py": "", "other/__init__.py": ""}


def test_module_list_loop(tmp_path):
    g = graph(tmp_path, {**PKG, "pkg/__init__.py": """
        import importlib
        _MODS = ["a", "b"]
        for _m in _MODS:
            try:
                importlib.import_module(f".{_m}", __name__)
            except ImportError:
                pass
        """})
    assert g.edges["pkg/__init__.py"] >= {"pkg/a.py", "pkg/b.py"}
    assert "pkg/c.py" not in g.edges["pkg/__init__.py"]
    assert g.dynamic == []


def test_inline_tuple_concat_and_comprehension(tmp_path):
    g = graph(tmp_path, {**PKG, "pkg/__init__.py": """
        from importlib import import_module
        A = ["pkg.a"]
        B = ["pkg.b"]
        for name in ("pkg.c",):
            import_module(name)
        mods = [import_module(n) for n in A + B]
        """})
    assert g.edges["pkg/__init__.py"] >= {"pkg/a.py", "pkg/b.py", "pkg/c.py"}
    assert g.dynamic == []


def test_parametrize_rows_and_local_name(tmp_path):
    g = graph(tmp_path, {**PKG, "tests/test_p.py": """
        import importlib
        import pytest
        ROWS = [("pkg.a", "A"), ("pkg.b", "B")]

        @pytest.mark.parametrize("mod,cls", ROWS)
        def test_load(mod, cls):
            importlib.import_module(mod)

        def test_local():
            name = "other.x"
            importlib.import_module(name)

        def test_dunder():
            for pkg, hint in [("pkg.c", "pip install c")]:
                __import__(pkg)
        """})
    assert g.edges["tests/test_p.py"] >= {"pkg/a.py", "pkg/b.py", "pkg/c.py", "other/x.py"}
    assert g.dynamic == []


def test_unresolved_with_and_without_prefix(tmp_path):
    g = graph(tmp_path, {**PKG, "pkg/__init__.py": "", "other/load.py": """
        import importlib

        def plugin(name):
            return importlib.import_module(f"pkg.{name}")

        def anything(name):
            return importlib.import_module(name)

        def relative(name):
            return importlib.import_module("." + name, __name__)
        """})
    got = sorted((d["line"], d["prefix"]) for d in g.dynamic)
    assert got == [(5, "pkg."), (8, ""), (11, "other.load.")]
    assert [d["line"] for d in g.dynamic_reaching("pkg/a.py")] == [5, 8]
    assert [d["line"] for d in g.dynamic_reaching("other/x.py")] == [8]


def test_relative_with_package_string():
    specs = _specs('import importlib\nimportlib.import_module(".mod", "base.sub")\n')
    assert [True, None, 0, ["base.sub.mod"]] in specs
