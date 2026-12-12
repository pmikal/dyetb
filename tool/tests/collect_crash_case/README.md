Collect-crash case: a vendored self-test script (vendor/libx/selfcheck_test.py) ends the process at import,
so pytest dies during the collect-only run. dyetb check must stop with exit 2, "could not run", and say why.
