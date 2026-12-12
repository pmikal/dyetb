Vendored third-party folder. Its self-test script selfcheck_test.py is named like a test file,
and it calls sys.exit(0) when it is imported, so pytest's collection stops in the middle of the run.
