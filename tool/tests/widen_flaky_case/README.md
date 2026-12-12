Widen flaky case: the change touches line 2 of wf/core.py. The narrow test set (test_core) runs the line but checks nothing,
so the break survives there. Widening adds test_doubled, which reaches the line through wf.util and catches the break only on
its first run (a state file in tempfile.gettempdir(); check_widen_flaky_case.sh removes it before each run).
Expected: the break is "unstable", and it is among the findings. It must never be "survived".
