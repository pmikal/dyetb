# Which mutations does each test detect?

Use the **detailed** local report from a check, observation, audit or suite run.
An anonymized metrics artifact omits the test names and individual outcomes
needed to build a matrix.

```sh
dyetb check --all-tests --json .dyetb/report.json
dyetb matrix .dyetb/report.json --expensive 2s --json .dyetb/matrix.json
```

A check can exit 1 when it finds a survivor. Its report is still useful.
The matrix command also accepts a directory and reads each nested
`report.json` independently. It never unions observations across files,
projects or revisions. The output contains private paths, pytest node IDs and
mutation locations. Keep it local.

## Interpret the evidence

Read each label as a description of the observed mutations in that run.

| Classification | Evidence |
| --- | --- |
| unique | At least one mutation had just this one observed test failure. |
| redundant | Every observed catch was also detected by another eligible test. |
| weak | The test passed one or more attempted mutations and caught none. |
| flaky | The unchanged test changed outcome across baseline runs. |
| unknown | No usable trials, a failed baseline or inconclusive evidence. |

The separate `expensive` flag uses the supplied baseline duration in seconds.
The default threshold is one second. A missing duration remains unknown.
A slow test can be the only check for a critical requirement.

The CLI writes one matrix per input under `reports`. Look up `tests[NODE_ID]`
for observed `catches`, repeated `confirmed` catches, `unique` catches,
`passed` mutations and `uncertain` results. Each list references IDs in
`mutations`. A timeout, collection problem, setup error or interrupted run
cannot prove that a particular test detected a change. A call-phase failure
can still be an unrelated exception. Review its cause.

## Review a potential reduction

An ordinary PR check can stop at the first failing test. Even with
`--all-tests`, it examines selected code and normally repeats only the first
catcher. Its matrix is limited. For a full measurement use `dyetb suite` and
the `matrix.json` it writes. Suite output contains a single matrix directly.
An unfinished or unreliable measurement never suggests removals.

For a completed suite the algorithm considers redundant tests in descending
duration order. It only sets a test aside when all of its catches were
confirmed and another confirmed witness remains for each one. The output
lists that **joint** review set in `removal_candidates` and a retained test
for each confirmed mutation in `witnesses`. This is a conservative heuristic.
It neither finds a provably smallest suite nor edits any tests.

Before removing anything, check that the tests serve the same requirement.
Mutations sample only part of the behaviour. Tests can also depend on shared
state or catch unexamined failures. Re-run the reduced suite and compare
its evidence with the original on the same revision. Keep weak, flaky and
unknown tests out of automatic removal decisions.

## Review a refactor

Choose two trusted commits that a reviewer considers behaviourally equivalent. From a disposable environment, run the exact baseline test files on both snapshots.

```bash
dyetb refactor HEAD~1 HEAD tests/test_shipping.py --trust-history --json .dyetb/refactor.json
```

The command copies the baseline test files to the refactored snapshot. A candidate must pass twice before and fail twice after with the same collected node set. A changed fixture, dependency or genuine regression may explain a difference. Review each candidate against the public contract before acting. Neither revision is modified. Both versions execute locally with your environment's permissions. Exit 0 means stable, 1 means review, 2 means execution error, 3 means the budget ended and 4 means inconclusive.
