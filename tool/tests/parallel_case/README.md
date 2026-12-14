# Parallel mapping case

Twelve test files, 24 tests of about 0.6 s each. Every test writes a file at a fixed place in the
repo and reads it back, so test runs sharing one copy of the repo would fail. `ratio` is checked
only for not being None, so some of its breaks go unnoticed.

`check_parallel_case.sh` runs `dyetb warm` and `dyetb check --all` with `--jobs 1` and `--jobs 4`
and checks that the maps (cache entries and digests) and the verdicts are equal, that no test
failed on unchanged code, and that four jobs mapped faster than one.
