# Resumable whole-suite audit

Run `dyetb suite` on a trusted checkout in a disposable test environment with the
project's ordinary pytest dependencies. This is a separate, expensive job for
building a [test effectiveness matrix](MATRIX.md). Keep `dyetb observe` on the
PR path. A temporary copy protects the checkout from mutation writes. It cannot
sandbox arbitrary Python, network access or changes to external services.

```bash
dyetb suite . --budget 60m --max-breaks 100
# Repeat on the same checkout and output directory to continue.
dyetb suite . --budget 60m
dyetb matrix .dyetb/suite/report.json
```

The optional `--max-breaks` limits newly attempted mutations. Reused rows do
not consume that allowance. The wall time target includes setup. Copies, hashing,
report writing and stopping a running process can add overhead. Set a separate
job timeout. If the budget cannot cover the full baseline or a single mutation,
increase the budget. A run interrupted during a mutation must retry that mutation.

## Scope of the evidence

1. Map pytest's collected suite against all detected or configured Python source
   files. Recheck the tests three times. Stable skips and expected failures stay
   excluded. Failed collection, an inconsistent baseline or an import from
   outside the working copy cannot certify a complete audit.
2. Select at most one mutation on each reached, eligible line under the same
   filtering rules as `check`. Unreached lines remain visible. Entirely untested
   behaviour needs a new test before mutation evidence is available.
3. For each mutation, run the full pytest suite without stopping at the first
   failure, in fresh processes. If any tests fail, rerun the clean suite and
   the mutated suite. Require the exact same failures on both mutated runs
   and none on the clean rerun. Unexpected skips, changes in collection, test
   setup errors, timeouts and crashes cannot count as confirmed catches.
4. Save mapped passes and all confirmed catches. An unrelated passing test
   provides no evidence about the changed line. A complete audit describes
   only the observed test configuration and mutation set. It cannot certify
   that a test is useless or automatically remove it.

This mode trades throughput for evidence. A caught mutation costs three suite
runs. For large suites use a pinned snapshot and allow multiple budget windows.
An audit of a new revision starts a new evidence set.

## Checkpoints and output

The default directory is `.dyetb/suite`. Use `--out DIR` to choose another
dedicated private directory outside the project or under its `.dyetb` folder.
Keep it out of version control. The reports can contain source, test names and
diagnostics. Use one writer per directory and never restore untrusted caches.

- `suite.json` records the snapshot hash, scope, status, exit code, elapsed
  time and planned, tested, attempted and reused counts.
- `report.json` holds evidence for this invocation and any reused rows.
  `matrix.json` appears when a baseline with test durations is available.
  A partial matrix offers no removal candidates.
- `progress.log` records setup and run progress. The `state` directory holds
  setup caches and one atomic checkpoint per completed mutation, grouped by
  snapshot and generation. Preserve the directory and `generation.json` across
  jobs. Use `--refresh` for a new generation. Older generations are left intact.

The snapshot includes project file paths, modes and contents, including fixture
data and hidden configuration, plus dyetb's Python code, Python and package
versions, pytest options and `--environment-key`. Folders excluded by the
workspace copy, including `.git`, `.venv`, `venv`, `.dyetb` and bytecode caches,
do not contribute project files. Symlinks and special files in the copied tree
are rejected. Project changes during the audit invalidate its results. Change
`--environment-key` or use `--refresh` after changes to services, other
environment variables or installed code that retains its package version.

| Exit | Status | Interpretation |
| --- | --- | --- |
| 0 | complete | All planned mutations judged. Review survivors and unreached lines separately. |
| 2 | error | Setup, collection, input or execution error. Check diagnostics. |
| 3 | partial | Budget, work limit, failing baseline or inconclusive evidence. Review the reason before resuming. |
| 4 | nothing_judged | No eligible mutation could be judged. |
