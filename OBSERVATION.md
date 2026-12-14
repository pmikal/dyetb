# Observe pull requests with dyetb

Start with a separate GitHub Actions job. It uses the repository's existing pytest environment and runs on a disposable runner. No GitHub App, model key or service is required. Leave the job out of required checks. Keep measurement separate from changes to the tests under review.

## Install

1. Copy [examples/shadow.yml](examples/shadow.yml) to `.github/workflows/dyetb.yml` in the project you want to measure. Replace `@main` with a reviewed commit SHA for reproducibility. The example uses the standard PR merge checkout and its first parent.
2. Use the same Python and test dependencies as CI. The default installs requirements files at the project root or tries an editable install. Set `install` to your normal setup command when that is insufficient. If earlier steps prepared the environment, set `python-version: ''` and `install: none` and ensure that Python is on PATH. The Action still installs dyetb. Use [test roots](tool/README.md) for projects with multiple pytest configurations. dyetb cannot infer test selection implemented only in CI scripts.
3. Run a small PR with a known missed assertion. Check the workflow summary and artifact, including how many breaks were judged. Also try a documentation-only change. Expect `nothing_judged` for the latter.
4. Keep `sample: '100'` and `group: observation` for the whole baseline. Every PR open, reopen and new push gets a job with no path or draft filters. The observation job runs the same mutation engine on every eligible revision, including changes with no Python source. Keep the same settings across the measurement window. A lower sampling rate remains available for other deployments.
5. Copy [warm.yml](examples/warm.yml) to `.github/workflows/dyetb-warm.yml` and run it once by hand on the default branch (**Run workflow**, 300-minute budget by default) before relying on PR runs. Its job summary page says whether the warm-up is complete. If the budget ended first, run it again: it continues from there. The nightly job then only updates what changed. See [first install](tool/README.md#first-install). Match the PR job's installation options and pin both workflows to the same reviewed version. Cache contents can include internal paths and test names. Use only in repositories where PR runners may access those data.
6. Optionally install [daily.yml](examples/daily.yml) for a daily, read-only report covering yesterday and today UTC. It checks out dyetb, uses the consuming repository's metadata and metrics, and uploads aggregate files there. This job does not run code from the reviewed PR. It flags missing artifacts, an incomplete download window and missing PR revisions. It does not include local feedback. Use the local helper below to build a cumulative history.

Use `pull_request`, read-only permissions, disposable runners, no secrets and no deployment credentials. Installation and pytest execute project code. A working copy protects files from dyetb's mutations but cannot sandbox tests. Treat artifacts from PRs as untrusted input. Never use `pull_request_target` to run a contributor's code.

### What gets stored

Shadow mode restores matching Actions caches by default. It never saves shared caches, posts comments or collects reactions. It uses the same fork fallback as `check`. The report records whether a clean rerun forced a switch to fresh processes. Set `no-fork: 'true'` to force fresh processes from the start. The five-minute example budget covers the check and optional intent replay. Setup is additional. The workflow timeout can stop a job before a record exists.

- The default artifact contains `metrics.json` with schema version 1, a run ID, a hashed PR key, timing, line and mutation counts, test selection information, findings by ID and operator, and optional intent counts. No test names, source text or diffs are included by dyetb. Hashes are linkable. Keep the data private.
- Set `details: 'true'` to review actual findings. This uploads a separate `report.json` with file paths, test names, diffs and potentially sensitive diagnostics for seven days. Anyone with artifact access may be able to read it. Keep it in the consuming repository. Leave this off if that audience is too broad.
- Nothing is sent to a dyetb service. The Action writes to the current GitHub repository. The CLI writes to local files.

| Status | Meaning |
| --- | --- |
| complete | At least one break was judged and the selected work finished without a flagged limitation. Inspect unreached lines separately. |
| partial | Some breaks were judged, but a budget, reliability, collection or other limitation affected the run. |
| nothing_judged | No mutation verdict. Check the budget and setup before drawing conclusions. |
| error | Setup or execution failed. Check the environment and base revision. |
| sampled_out | Deliberately skipped before running the project. |

A complete run can have findings. A successful job says nothing about whether the PR is safe. Check `budget_exhausted`, `check_exit`, `intent_exit` when present, and `status` separately. The CLI returns 2 on observation errors and 0 for recorded observations, including findings and skips. The example allows job failure so it cannot block merges. Compare observed runs with expected PRs, including missing and cancelled jobs.

## Daily review

Install dyetb locally with `python -m pip install ./tool` from its checkout. From the consuming project, use an authenticated GitHub CLI with read access to Actions.

```bash
bash /path/to/dyetb/examples/review.sh
# If detailed reports were enabled and may be stored locally
DETAILS=1 bash /path/to/dyetb/examples/review.sh
```

The helper looks at the latest 1,000 completed PR runs of `dyetb.yml`. Override `LIMIT` or `WORKFLOW` as needed. It saves results by GitHub run and attempt under `.dyetb/observations`, reports missing metrics and refreshes `summary.json`. Keep the directory out of version control or supply a private directory as the first argument. Run this daily or on demand. No repository write permission is needed.

You can also measure locally in the project, using a fresh output folder per run.

```bash
dyetb observe . --base HEAD~1 --key 'team/project#42' --budget 5m --out .dyetb/observations/run-1
dyetb summary .dyetb/observations --details --limit 5
```

Use a consistent key per PR. Local observations retain detailed files. Daily totals include all distinct downloaded run IDs. Group totals and review use the newest workflow per PR and latest available attempt per project in that workflow. Collect separate projects together in a single workflow. The helper fetches the latest attempt GitHub lists for each run. Retain the local history to preserve earlier downloads.

### Account for every PR

GitHub can skip workflow creation, for example on a merge conflict. A count of uploaded artifacts alone would hide those PRs. Set `SINCE` to the UTC start date of your measurement window, for example:

```bash
SINCE=2026-03-01 bash /path/to/dyetb/examples/review.sh
dyetb reconcile .dyetb/observations --since 2026-03-01 --details
```

Reconciliation compares every PR opened since that date, including closed and merged PRs, with the downloaded PR keys and head revision hashes. It reports missing PRs, stale heads, heads with any verdict and heads with at least one complete run. A head can be observed while nothing was judged. Pending jobs, missing artifacts and expired records may all explain gaps. Recheck after the jobs finish. Exit 1 flags gaps or sampled-out heads, exit 2 means the inventory could not be read. Use the repository's canonical owner/name casing with `--repo`. The daily run window and the cohort of newly opened PRs are separate denominators.

The summary reports p50 and p95 for setup, check time and the Action combined. The Action clock excludes checkout, Python setup, artifact upload and queuing. Timing is per job. PR counts deduplicate retries. A catch due solely to a timeout, crash or collection problem is recorded separately from a test failure and makes the observation partial.

### Teach the review queue

Use the run and finding IDs printed by `summary`. Inspect the actual change and its intended behaviour before voting.

```bash
D=.dyetb/observations
dyetb feedback "$D" RUN_ID FINDING_ID useful --actor human --reason 'Missing boundary case'
dyetb feedback "$D" RUN_ID FINDING_ID verified --actor ci
dyetb feedback "$D" RUN_ID FINDING_ID merged --actor human
dyetb summary "$D" --json "$D/summary.json"
```

Votes are `useful` or `not-useful`. Repairs can be recorded as `verified`, `merged` or `removed`. Record only events you actually observed. These entries are local attestations. Use `dyetb verify` for the execution evidence. Reasons stay in `feedback.jsonl`.

For each mutation operator the review priority is (human useful votes + 1) / (human votes + 2). The latest vote per PR, finding and actor counts. Agent and CI votes are tallied separately. A human vote or a recorded merge removes that item from pending review. Ranking never suppresses future checks. This is a simple starting point, sensitive to who chose to vote.

## Challenge the implementation

Write expectations from the issue or agreed contract before looking at the patch. Supply a JSON manifest and an executable pytest test per expectation. Place these checks outside default discovery if they should remain independent of the mutation baseline.

```json
{
  "requirements": [
    {
      "id": "minimum",
      "expectation": "An order of exactly 100 qualifies for free shipping.",
      "test": "contracts/shipping.py::test_exact_threshold"
    }
  ]
}
```

Run `dyetb intent requirements.json --json intent-results.json` or set the Action input `intent: requirements.json`. In observation mode dyetb gives this step up to half the budget first, then uses the remaining time for mutations. Each node runs twice. An assertion failing twice at the same line in the test file is a candidate for review. Skips, inconsistent runs, infrastructure errors and budget exhaustion have separate verdicts. Standalone exit codes are 0 for passing checks, 1 for candidates, 2 for errors, 3 for budget and 4 for inconclusive checks. Inspect individual verdicts for mixed runs.

The text records what the test is meant to check. dyetb cannot determine whether the test implements that text faithfully or whether the expectation was independent of the patch. For optional generation from the original issue, use [propose-intent](INTENT.md) with an adapter you select. Drafts remain outside automatic execution.

## Measure outcomes

Keep `group: observation` during baseline collection. Later, an external experiment can assign PRs to A, B, C or D before work starts. Set `group` or CLI `--group` to label each run consistently. Labels do not randomise PRs or trigger interventions.

Define an observation window and attribution rules before comparing groups. For example, count confirmed regressions traced to the PR within 30 days, total development cost including agent and runner costs, and generated tests independently judged redundant under a fixed rubric. Record cumulative PR totals after review.

```bash
dyetb outcome .dyetb/observations RUN_ID --regressions 0 --cost-usd 2.40 --unnecessary-tests 1
```

Omit unknown values. Zero means someone measured zero. Later entries update only the supplied fields for that PR. The summary gives totals and observed denominators. It cannot infer escaped defects from reverts, identify redundant tests automatically or establish a causal reduction from observation alone.

## Nightly and historical analysis

[The optional nightly workflow](examples/nightly.yml) traces candidate fixes over seven days and runs a bounded whole-suite audit on trusted default-branch code. Configure the test installation step for your CI environment. The job reports aggregate counts only. No PR code or historical tests run in its attribution step.

For a large suite, set repository variable `DYETB_AUDIT_SHA` to a trusted full default-branch commit. Keep the revision and Python environment fixed until the audit completes. Enable `DYETB_AUDIT_CACHE=true` only if all readers of the repository cache may see private test, source and mutation data. Otherwise keep checkpoints on a private runner and follow [the suite guide](SUITE.md). A new revision invalidates the previous audit. Checkpoint reuse on the same revision does not solve the cost of running an entire suite per mutation.

Use a separate directory for each experiment. In one private workspace you can combine live observations, historical and audit evidence.

```bash
dyetb attribute --since 90d --observations .dyetb/observations --observations .dyetb/replay --json .dyetb/attribution.json
dyetb digest .dyetb --json .dyetb/digest.json
```

Only pass existing observation directories. A historical line match requires the private detailed PR report or a replay with a matching revision. The metadata-only default cannot establish overlap. A missed mutation and a subsequent fix on the same line are worth inspecting. That overlap alone cannot establish that the finding would have prevented the bug.

The digest reads versioned `metrics.json`, `intent-counts.json`, `suite.json` and its matching `matrix.json`, `replay.json` and `attribution.json`. It keeps audit snapshots separate and excludes historical replay from live PR counts. Missing dollar costs remain unknown. The daily workflow covers downloaded observations only. Run the digest on a private directory containing the other reports to include them.
