import pkg.does_not_exist  # noqa: F401  (an import error at collection, on purpose)


def test_never_runs():
    assert True
