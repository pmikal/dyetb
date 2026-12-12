# dyetb

**Do you even test, bro?**

**Independent quality control for agent-written Python code and pytest suites.**

Your tests pass. Your coverage is green. But would your tests notice if the code you just changed stopped working?

dyetb tries small breaks on changed lines and shows which ones the tests missed. Give a finding to your coding agent, then use dyetb to check whether its new test catches that specific break. You can also replay independent requirements against the proposed code, even when every existing test passes.

[Observe pull requests](OBSERVATION.md) · [Install locally](#install) · [Agent workflow](tool/README.md)

A real report, from one of the small apps an AI coding agent wrote, with its tests, while dyetb was being developed: a scheduled job that emails a reminder to users whose subscription expires in 7 days. The app has no commit history, so `--all` treats every line as changed. Trimmed to one finding:

```
$ dyetb check --all
dyetb check: 98 changed lines (74 with code) in 1 file (base: --all: every line counts as changed)
  31 lines are run by tests; 14 lines are run by no test
  ...
  15 of 15 breaks tried in 6 s of a 120 s budget: tests noticed 13, no test noticed 2
  ...

No test noticed these changes:
  expiry_reminder.py:49  in build_message()
      removed `msg["Subject"] = "Your subscription expires soon"`
      4 tests run this line, and all still passed:
        tests/test_expiry_reminder.py::ReminderTests::test_only_exactly_seven_days_out
        tests/test_expiry_reminder.py::ReminderTests::test_rerun_does_not_duplicate
        tests/test_expiry_reminder.py::ReminderTests::test_failure_isolated_and_retried_later
        and 1 more
      id 17d8c2e4e207   (if this is not worth a test: dyetb mark 17d8c2e4e207 not-useful)
  ...
```

With the break, every reminder goes out with no subject line. Four tests run the line and all still pass. They check who gets an email, on which day, that nobody gets two, and what the body says, but none looks at the subject. Coverage said this line was tested. It was run. It was never checked.

## Why this exists

When an agent writes both the implementation and its tests, both can repeat the same mistake. A test that protects the wrong discount threshold can pass every time. We want to answer two different questions.

- **Hardening.** Would a test fail if the implementation changed in a specific way?
- **Catching.** Does the proposed code already contradict a requirement that someone specified independently?

Mutation testing answers the first question. Google showed how to focus it on code review. Meta demonstrated how to use surviving mutations to guide test generation. For the second question, dyetb can run pytest checks supplied with an independent specification. Authors and reviewers still decide what the software should do.

## What success looks like

**Research objective only. The numbers below are placeholders. We have no measured production effect yet.**

> Across X autonomous pull requests, dyetb reduced escaped regressions by X%, increased development cost by Y%, and reduced unnecessary test generation by Z%.

To make that claim we need a comparison group, consistent follow-up and real outcomes. A higher mutation score alone cannot establish it. [Start collecting a baseline](OBSERVATION.md).

## What it does

`dyetb check`
Breaks only the lines your commit changed, at most one break per line. Skips lines that are not worth a test, such as logging and progress bars. Sets flaky tests aside so they cannot pretend to catch anything. Reports plain sentences, not a score.

`dyetb check --tasks .dyetb/tasks` and `dyetb verify ID TEST_FILE`
Give an agent the mutation diff, the tests that missed it and a concrete goal. Replay the proposed test twice on each version. Review why the test failed before accepting it.

`dyetb observe` and `dyetb summary` (preview)
Observe every PR and update without posting comments or changing tests. Use `dyetb reconcile` to find missing PRs and stale revisions. Rank findings using human decisions and track repairs, cost and later regressions. The [GitHub workflow](examples/shadow.yml) requires read access only.

`dyetb intent requirements.json` (experimental)
Run supplied pytest expectations twice and flag repeated assertion failures for review. [Draft independent checks from a spec](INTENT.md) with your own adapter. The default workflow makes no model calls.

`dyetb keep path/to/test_new.py` (experimental)
Keeps a new test only if it catches a break that no existing test catches. Built for agent loops: the agent writes a test, dyetb tells it whether the test earns its place and what it should aim at instead.

`dyetb audit` (experimental)
A report on the whole suite: code no test would notice breaking, tests that catch nothing or only repeat another test, flaky tests, tests that need the network or a database, and where the time goes.

## From a pull request to a regression

| Question | Command | Evidence |
| --- | --- | --- |
| Which tests catch the same breaks? | [`dyetb suite`](SUITE.md) and [`dyetb matrix`](MATRIX.md) | Repeatable catches, untested changes and redundant-test candidates on a single snapshot |
| Does the patch contradict an independent requirement? | [`dyetb auto-intent`](AUTO_INTENT.md) | Generated pytest checks in isolated containers, with optional adjudication and mutation verification |
| Where might an escaped bug have started? | [`dyetb attribute`](ATTRIBUTION.md) | Candidate origins from Git, confirmed incident imports and optional corrective test replay |
| Would another version of dyetb have helped? | [`dyetb replay`](REPLAY.md) and `dyetb compare` | Matched historical changes, with lost verdicts and incomplete pairs reported separately |
| Which tests depend on an implementation detail? | [`dyetb refactor`](MATRIX.md#review-a-refactor) | Tests that repeatedly fail on a refactor you reviewed as behaviour-preserving |

These capabilities are experimental. The [observation guide](OBSERVATION.md) covers the PR, cache, nightly and daily workflows. Start with a trusted, disposable test environment. Keep the detailed evidence in the project being measured.

## What it is not

dyetb cannot tell you whether your code does the right thing. It tells you whether your tests would notice if the code stopped doing what it does now.

It does not ask you to restructure your repo, adopt a framework or change how you write tests. Point it at a commit. Read the report.

## Does it work?

Early numbers, measured before release on 12 public open-source Python repos:

- 100 commits checked, 50 with breaks tried (the rest had nothing to break, or dyetb could not get that far: see known limits). Across those, 2,042 deliberate breaks: existing tests caught 1,704 of them, 83 percent. No test noticed 262.
- From those 262, 20 were drawn at random, at most 4 per repo, so the sample spreads across repos rather than weighting the busiest ones. Was each worth a test? Three AI reviewers per finding, by majority: 13 of 20, one short of the 14 we set as our pass mark before we started. An independent reviewer that read the source and every named test: 14. An earlier marking: 10.
- For 18 of the 20, an agent wrote a test that passes on the real code and fails on the break. Of the other two, one test did not catch the break, and one session was stopped by an API error before it wrote a test.

Google reported 70.6 percent productivity among Python findings that received explicit developer feedback. Our model reviews and developer votes measure different things.

## Install

Not on PyPI yet. Until the first release, install from a clone of this repo:

```
pip install ./tool
```

Requires Python 3.10+ and pytest.

```
dyetb check                 # changes since your main branch
dyetb check --base HEAD~1   # changes in the last commit
dyetb check --budget 5m     # time limit for the whole run (see known limits)
dyetb mark <id> not-useful  # dismiss a finding
```

To observe without commenting, copy [the example workflow](examples/shadow.yml) and follow [the setup guide](OBSERVATION.md).

A GitHub Action that runs `dyetb check` on pull requests and posts the report as a comment is described in [tool/README.md](tool/README.md#github-action).

## Status

Preview. `check` is the main command. `keep` and `audit` are experimental.

Known limits:
- If a catching test fails on unchanged code only under fork reuse, dyetb switches to fresh Python processes and retries the break. This costs time. Use `--no-fork` to disable reuse from the start.
- Suites with tens of thousands of tests are slow on a cold run. A cache makes later runs faster.
- Tests that run against an installed copy instead of the working tree are not supported.
- `--budget` is a target, not yet a guarantee. In our 100 measured checks, 80 finished within it, 14 ran up to 10 s over and 5 ran 23 to 50 s over. One ran about an hour over: tests that depend on the order they run in made dyetb judge some breaks again and again. Each break now stops after 5 such rounds and is reported as not judged; that repo has not been measured again since.
- `keep` first runs the whole existing suite under coverage. Its budget now covers that step, but on a large suite the budget can run out there, and keep then says it could not judge the test (exit 3).
- `keep` can wrongly refuse to run, saying the tests import code from outside the working copy, when an installed package has a file whose path ends the same way as one of yours (for example `utils/__init__.py`). We saw this in 6 of 13 repo snapshots. The cause is found; the fix is next.
- Some repo layouts are not handled yet. If dyetb fails on yours, please open an issue. Describe the symptom and the general shape of the repo. If the repo is private, leave out its code and any file, function, test or system names (see [CONTRIBUTING.md](CONTRIBUTING.md)).

## Credits

dyetb implements ideas from published research:

- Petrović, Ivanković et al., [Practical Mutation Testing at Scale](https://arxiv.org/abs/2102.11378), Google.
- Foster, Gulati, Harman et al., [Mutation-Guided LLM-based Test Generation at Meta](https://arxiv.org/abs/2501.12862).
- Vera-Pérez et al., [A Comprehensive Study of Pseudo-tested Methods](https://arxiv.org/abs/1807.05030).

## License

Apache-2.0. See LICENSE and NOTICE.
