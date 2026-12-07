# dyetb

**Do you even test, bro?**

Your tests pass. Your coverage is green. But would your tests notice if the code you just changed stopped working?

dyetb finds out. It takes the lines your commit changed, breaks each one on purpose, and runs the tests that reach it. If every test still passes, it tells you: this line is unguarded, here is the break, here are the tests that missed it.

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

Coverage tells you which lines ran. It does not tell you whether any test would fail if those lines were wrong. That gap is where bugs live, and it gets wider when agents write the code and the tests.

The fix has been known for decades: mutation testing. Break the code, see if the tests notice. In practice almost nobody runs it, because classic tools break the whole codebase, take hours and hand you thousands of results to sort.

Google made it practical. They break only the lines in a code review, skip lines not worth testing, and show developers a handful of findings at a time. Developers found most of them useful. Meta went further: generate a test and keep it only if it catches a break nothing else catches.

Neither system is public. dyetb brings both ideas to any Python repo with pytest.

## What it does

`dyetb check`
Breaks only the lines your commit changed, at most one break per line. Skips lines that are not worth a test, such as logging and progress bars. Sets flaky tests aside so they cannot pretend to catch anything. Reports plain sentences, not a score.

`dyetb keep path/to/test_new.py` (experimental)
Keeps a new test only if it catches a break that no existing test catches. Built for agent loops: the agent writes a test, dyetb tells it whether the test earns its place and what it should aim at instead.

`dyetb audit` (experimental)
A report on the whole suite: code no test would notice breaking, tests that catch nothing or only repeat another test, flaky tests, tests that need the network or a database, and where the time goes.

## What it is not

dyetb cannot tell you whether your code does the right thing. It tells you whether your tests would notice if the code stopped doing what it does now.

It does not ask you to restructure your repo, adopt a framework or change how you write tests. Point it at a commit. Read the report.

## Does it work?

Early numbers, measured before release on 12 public open-source Python repos:

- 100 commits checked, 50 with breaks tried (the rest had nothing to break, or dyetb could not get that far: see known limits). Across those, 2,042 deliberate breaks: existing tests caught 1,704 of them, 83 percent. No test noticed 262.
- From those 262, 20 were drawn at random, at most 4 per repo, so the sample spreads across repos rather than weighting the busiest ones. Was each worth a test? Three AI reviewers per finding, by majority: 13 of 20, one short of the 14 we set as our pass mark before we started. An independent reviewer that read the source and every named test: 14. An earlier marking: 10.
- For 18 of the 20, an agent wrote a test that passes on the real code and fails on the break. Of the other two, one test did not catch the break, and one session was stopped by an API error before it wrote a test.

For comparison, Google reported 70.6 percent of Python findings productive. A small sample and an early tool, but a promising start. We publish the method and the limits along with the numbers.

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

A GitHub Action that runs `dyetb check` on pull requests and posts the report as a comment is described in [tool/README.md](tool/README.md#github-action).

## Status

Preview. `check` is the main command. `keep` and `audit` are experimental.

Known limits:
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
