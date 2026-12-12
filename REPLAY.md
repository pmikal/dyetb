# Historical replay

How often would today's dyetb have found a gap on an earlier change? Start in a
local Git checkout containing the relevant history. Keep replay data separate
from live PR observations and out of version control.

```sh
dyetb replay --since 90d --out .dyetb/replay
```

With no execution option this only inventories history. The default ref is
`HEAD`. Use `--ref main` to choose another local ref. Use an explicit UTC date
such as `--since 2026-03-01` and a pinned ref to reproduce a cohort.

## Run the historical suite

Build the [sandbox image](sandbox.Dockerfile) in the dyetb checkout. Install the
project's test dependencies in a derived local image before replay. Use an
immutable image reference when comparing results. From the project root run

```sh
dyetb replay --since 90d --image dyetb-sandbox:local --budget 1h --per-commit 5m --out .dyetb/replay
dyetb summary .dyetb/replay --details
dyetb attribute --since 90d --observations .dyetb/replay --json .dyetb/attribution.json
```

The container runs offline. Each check gets a separate temporary checkout
with an independent Git object pack for the selected revision and its first
parent. Only use credential-free histories. Tracked files from **both**
revisions may be readable through the pack, including files normally excluded
from the sandbox working directory. No original Git configuration, remotes or
shared object database are copied. The working directory and the original
repository's branch, index and history remain in place.

For a trusted history only, `--trusted-local` instead of `--image IMAGE` runs
historical pytest and project code directly on the host with the current
Python interpreter, environment, filesystem and network privileges. A temporary
checkout does not isolate test code. Never use this mode for untrusted PRs.
The container option never retries a failed run on the host.

## Interpret the evidence

- The unit is a first-parent **commit**, including merges and squash commits.
  It may represent several PRs or just part of one. Root commits have no base
  and are excluded. Uncommitted files and later regression tests are absent.
  Shallow history is flagged. Symlinks and submodules fail snapshot creation.
- Each change uses a cold check with no fork reuse. Tests run with the
  dependencies available in the chosen environment. Results can differ from
  historical CI, especially when dependencies or CI-only settings have changed.
- `--limit 20` processes the next 20 new commits, newest first. Resume in the
  same directory. Previously recorded attempts, including errors, are reused.
  Use a fresh directory to rerun or to change the tool, environment or
  per-commit budget. Keep a single writer per directory.
- `replay.json` lists the current window, total, attempted, reused, pending,
  judged commits, finding counts and budget exhaustion. A whole-run budget is
  a time target. Snapshot preparation and checks consume it together. Per-run
  records live under `runs/<commit>/`. The ordinary summary aggregates **all**
  downloaded or recorded metrics in its directory. Its PR keys represent
  commits for the `replay` group. A window that has moved can differ from that
  cumulative summary.
- Exit 0 means the inventory or requested batch ran. Inspect pending records
  before claiming complete coverage. Exit 2 flags execution errors, 3 an
  exhausted overall budget with work pending and 4 an empty window or no
  mutation verdict in an executed batch. The detailed reports and Git
  identifiers are private project data.
- Linking a later fix to a surviving mutation identifies a plausible missed
  test. It cannot establish that the generated test would have prevented the
  defect or that the change reached production.

## Compare two builds

Keep the same history, dependency environment, budgets and revision range for both builds. Store their output in separate directories and run

```sh
dyetb compare /private/before /private/after --json /private/paired.json
```

Pairs must have the same head and first parent. A lost verdict or partial run is counted separately from a decrease in findings. More reported findings can mean more false alarms. Check corrective tests and incident data before interpreting any change as an improvement.
