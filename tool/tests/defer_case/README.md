# Deferred test files case

`tests/test_heavy.py` (six tests of 0.4 s) is the only test file that runs `clamp()`.
`check_defer_case.sh`:

1. `dyetb warm --defer-slowest 1` defers it: listed, not mapped, in the times report as deferred;
   per-batch times in the progress; the times report in the cache and at `--times-report`;
2. `dyetb check --all` with that cache does not run it, and reports `clamp()`'s lines as not
   judged (deferred), never as "no test runs";
3. `dyetb warm` without `--defer` maps it and clears the deferred list;
4. `dyetb check --all` then judges `clamp()`;
5. `--defer` with a pattern that matches nothing says so.
