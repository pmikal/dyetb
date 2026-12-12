Subprocess flaky case: flakypkg has three modules, each with one function whose line 3 (flag = True) is seen only by a child-process test.
Module A's child test breaks for good (state file, fails on unchanged code): expected "not judged: a test that runs this line is unreliable".
Module B's child test catches the break only once (state file, then passes): expected "unstable". Module C's child test is plain: expected "caught".
The state files live in tempfile.gettempdir(); check_subproc_flaky_case.sh removes them before each run.
