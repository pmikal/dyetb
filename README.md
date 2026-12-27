# dyetb · Do you even test, bro?

**Shows which changes to your code your pytest suite does not notice.**

**Status: preview.** In a [pilot on 10 real bugs](EVALUATION.md#does-it-help-an-agent-catch-real-bugs-pilot-no-sign-of-it), a coding agent
found 9 without dyetb and 6 with it. We have no evidence that using dyetb leads to better tests or fewer bugs. The pilot had
problems of its own, listed there, so it does not settle the question either.

dyetb breaks changed code on purpose, one small change at a time, and runs your tests. A break that no test notices becomes a task
for your coding agent, and dyetb checks the answer by running the new test against the original and the broken code.

**37 public repositories · 175 historical commits** · [Study results](EVALUATION.md)

In a follow-up on 10 repositories, an agent wrote tests that notice the deliberate change for **15 of 17** selected gaps and dismissed two with reasons.

[Try it locally](#try-it-locally) · [Observe every pull request](OBSERVATION.md) · [Connect an agent](tool/README.md#using-dyetb-from-an-agent)

## Would your tests catch a duplicate email?

An agent built a [subscription reminder job](examples/p5/reminder) and wrote a test called
`test_rerun_does_not_duplicate`. Then dyetb made this change in a temporary copy.

```diff
-        conn.commit()
+        pass
```

**All five tests still passed.** The duplicate check ran the job twice on the same
database connection. It could see the unsaved update. A new process would lose it
and could send the same reminder again.

The fix was a test that checks this. Close the database, reopen it, run the job again and
assert that only one email went out. [Run the example](EVALUATION.md#reproduce-the-reminder-example)
to see the test pass twice on the original code and fail twice with the commit removed.

## Isn’t this just mutmut?

Both tools use mutation testing. dyetb focuses on the pull request and tries at most
one mutation per eligible changed line. With `--tasks`, every missed mutation becomes
a task with a diff, the tests that missed it and a command that checks the repair.
You can swap coding agents and keep the same executable acceptance check.
[Exploratory comparison](EVALUATION.md#mutmut-comparison)

## Try it locally

From a clone of this repository, with Python 3.10+ in a virtual environment:

```sh
python -m pip install ./tool
dyetb check examples/p5/reminder --all
```

Expect two findings and exit code 1. The other missing check is the email subject.

In your own project, install dyetb into the environment where pytest already works.
Run this from your feature branch to check the diff against the main branch.

```sh
dyetb check --tasks .dyetb/tasks
```

1. **Find a gap.** dyetb reports untested lines, missed mutations and incomplete checks separately.
2. **Hand it to any coding agent.** Each task includes the diff, the tests that missed it and a concrete goal. Ask for a test of observable behavior, or a reason to dismiss the finding.
3. **Verify the repair.** Run the task's `dyetb verify ID TEST_FILE` command. Review why the test failed. A test can catch a mutation and still protect the wrong behavior.

The core loop runs locally without a model key or hosted service.

## Two questions for an autonomous pull request

| Question | How to test it |
| --- | --- |
| Would the tests notice if this code changed? | [Mutate the diff](tool/README.md) and replay the agent's proposed test against both versions. |
| Did the agent implement the wrong behavior in the first place? | [Start from an independent requirement](INTENT.md) and run its pytest checks against the patch. An [external agent](AUTO_INTENT.md) can draft checks from the specification. |

For example, a test can perfectly protect a 30-day refund window when the policy says 14 days. Mutation testing can show the threshold is protected. The policy supplies the expected answer.

## What we measured

| Study | Result |
| --- | --- |
| 100 commits in 12 repositories | Existing tests missed **262 of 2,042** deliberate changes. Only 50 commits reached mutation execution. |
| 75 commits in 25 other small public repositories | **86 of 86** reported misses survived two full-suite runs. **25 of 25** repositories passed every applicable evaluation check, rechecked from scratch with no verdicts reused. |
| Agent follow-up on 10 of those repositories | **15 of 17** selected tasks produced verified tests. The agent dismissed two with reasons. |
| Pilot on 10 real bugs, same agent with and without dyetb | **6 of 10** found with dyetb, **9 of 10** without. |

The first three measure deliberate changes, not real bugs: whether tests notice them, and whether an agent can write a test that does.
Only the pilot looked at real bugs, and it showed no benefit. **Effect in production is unknown.** [See the breakdown, the pilot's
limits and the proposed production study](EVALUATION.md).

## Run it across a software factory

Start with the [read-only GitHub Actions workflow](examples/shadow.yml). It observes every PR and update without posting comments, editing tests or blocking merges. [Set up the baseline](OBSERVATION.md) with your normal CI dependencies and disposable runners. Warm the cache once by hand before relying on PR runs ([first install](tool/README.md#first-install)).

- **Learn from reviewers.** Record which findings people acted on or dismissed and use those decisions to rank future findings.
- **Compare runs.** [Replay the same changes](REPLAY.md) and compare verdicts, including changes that timed out.
- **Investigate test value.** [Compare what tests catch](MATRIX.md), [audit the suite](SUITE.md) and [trace later incidents](ATTRIBUTION.md). Treat overlap and suspected origins as leads for review.

**Preview.** Expect changes, and do not rely on it as a gate. Start with `check` and `verify`. Observation is in preview. Intent generation, attribution and suite analysis are experimental. Large suites can exhaust the budget before a verdict, and whole-suite maps for very large, fast-moving repos are a [known limit](tool/README.md#known-limits). A check that judges nothing never exits successfully. [CLI reference and limitations](tool/README.md)

## Run fewer tests: the test intelligence layer (experimental)

An ordinary test run can leave behind what each test depended on. `dyetb record -- pytest` does that with no separate mapping job, `dyetb merge` joins the records of any number of shards into one file, and `dyetb select` says which tests a change cannot affect, with a reason for every test that must run:

```sh
dyetb record -- pytest -q
dyetb merge .dyetb/records
# ...edit...
dyetb select --json plan.json
dyetb record --plan plan.json -- pytest -q
```

A test is left out only when everything it was recorded to depend on is unchanged. New, unrecorded, unreliable and unclear tests always run. `dyetb check` uses the same index to try the tests most likely to notice first.

It is conservative, not proven: [the known limits](docs/contract/ARCHITECTURE.md#known-limits) are listed, and [shadow mode](docs/contract/SHADOW.md) shows on your own repo what it would have missed before you let it skip anything. The commands, JSON schemas, exit codes and CI examples are in the [integration contract](docs/contract/README.md).

## Later work

Planned but not scheduled: [docs/ROADMAP.md](docs/ROADMAP.md).

## Credits

dyetb implements ideas from published research:

- Petrović, Ivanković et al., [Practical Mutation Testing at Scale](https://arxiv.org/abs/2102.11378), Google.
- Foster, Gulati, Harman et al., [Mutation-Guided LLM-based Test Generation at Meta](https://arxiv.org/abs/2501.12862).
- Vera-Pérez et al., [A Comprehensive Study of Pseudo-tested Methods](https://arxiv.org/abs/1807.05030).

## License

Apache-2.0. See LICENSE and NOTICE.
