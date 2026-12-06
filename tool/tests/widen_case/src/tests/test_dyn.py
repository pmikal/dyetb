import importlib


def test_square():
    m = importlib.import_module("toy" + ".dyn")
    assert m.square(3) == 9
