import pkg.mod


def test_module_loads():
    assert pkg.mod.__name__ == "pkg.mod"
