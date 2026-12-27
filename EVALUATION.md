# What dyetb has measured

Two development studies covered **175 commits in 37 distinct public Python repositories**.
These were historical commits. We have no measured production PR count or estimate of regressions prevented.
In a pilot on 10 real bugs, [an agent with dyetb found fewer than the same agent without it](#does-it-help-an-agent-catch-real-bugs-pilot-no-sign-of-it).
The runs used different development versions and informed fixes, so they are not a held-out evaluation of the current release.

## Can existing tests detect a change?

Across 100 commits in 12 repositories, 50 reached mutation execution. The other 50 include
changes with no eligible lines and runs that did not get far enough to try a mutation.

| Outcome | Mutations |
| --- | ---: |
| Existing tests detected the change | 1,704 |
| No selected test detected it | 262 |
| Only tests set aside as unreliable reached it | 76 |
| **Total** | **2,042** |

A random sample of 20 misses, capped at four per repository, exposed a distinction
that matters for agent evaluation. An agent produced a verified test for **18 of 20**.
Yet three sessions of the same model judged just **13 of 20** worth a test by majority vote,
below the preset target of 14. A separate model reviewing the source and tests chose 14.
These are model judgments. Developer acceptance remains unmeasured.

## Can we trust the selected tests?

The sample is 25 small public Python repositories, separate from the 12 above, each with 50 to
2,000 tests and a suite under three minutes. We checked three commits each with a ten-minute
budget per commit and no cache. We compared full pytest runs twice on the original and twice on
the mutated code. A new failure or collection error counted against a reported miss.

**Final run.** Every check was run again from scratch on the final tool. No verdict was reused.

| Check | Result |
| --- | ---: |
| Reported misses with no new full-suite failure | 86/86 |
| Sampled catches reproduced by the named test | 194/194 |
| Collection count matched plain pytest with each subproject's own pytest settings | 44/44 |
| No crash, consistent exit status and within budget where assessed | 74/74 |
| Repositories passing all applicable checks | 25/25 |

**First run**, after three test selection fixes, for comparison:

| Check | Result |
| --- | ---: |
| Reported misses with no new full-suite failure | 87/90 |
| Sampled catches reproduced by the named test | 159/159 |
| Collection count matched the test selection in each repository's CI | 36/44 |
| No crash, consistent exit status and within budget where assessed | 74/74 |
| Repositories passing all applicable checks | 17/25 |

Between the two runs: three more fixes (a pytest crash during collection is "could not run",
non-repeating catches are "unstable", and tests that fail only when forked are run in new
processes), collection compared with the repository's own pytest settings instead of CI-only
options, and no verdicts reused.

The same repositories informed the fixes. Before any fix, 86 of 101 reported misses held up.
The finding set changed as test selection improved. Unstable results were tracked separately.
These are 25 small repositories, not a held-out sample.
**86/86 measures agreement with the full suite, not detection of real bugs.**

For a separate agent exercise we selected up to two full-suite-confirmed misses per
repository from the initial run. Across ten repositories, fresh Haiku sessions
verified 15 of 17 tasks and dismissed two with reasons. The agent saw the target
mutation. This tests directed repair. To evaluate generalization, keep a real fault
hidden from the agent and score its test against that fault.

## Does it help an agent catch real bugs? Pilot: no sign of it

In December 2026 we ran a small pilot on **10 real bugs** from 10 public Python libraries. Each had been fixed after the
training cutoff of the model used. **The agent without dyetb detected 9 of 10. The same agent with dyetb detected 6 of 10.**
Every bug found with dyetb was also found without it.

**Setup.** For each bug, one session per arm wrote tests for the fixed code, without being told that there had been a bug or
where. Both arms had the same strong test-writing prompt, model (claude-sonnet-5-5), environment and budget; the second arm
also had `dyetb check`, `verify` and `mark`. A bug counts as detected when an added test passes three times on the fixed code
and fails three times on the buggy code. The design and the rule for a larger run were written down before the first session.
Scoring was scripted and blind to the arm. No bug was dropped.

| Bug (project, fix commit) | Agent alone | Agent with dyetb | Tests added, alone / with | First `dyetb check` returned after |
| --- | --- | --- | ---: | ---: |
| attrs 97f8d17 | detected | detected | 183 / 71 | 179 s |
| multipart 6acc6db | detected | **missed** | 85 / 99 | 174 s |
| json-repair c6b21d4 | missed | missed | 391 / 284 | 177 s |
| sqlparse 111b35c | detected | detected | 374 / 91 | 180 s |
| wcmatch af7d722 | detected | **missed** | 40 / 22 | 183 s |
| kafka-python 3a522de | detected | **missed** | 62 / 54 | 238 s |
| pylatexenc b0c66e6 | detected | detected | 83 / 54 | 2 s (nothing it can break) |
| cyclonedx-python-lib d1a6276 | detected | detected | 61 / 64 | 93 s |
| habluetooth e21c782 | detected | detected | 94 / 57 | 180 s |
| sphinx-autodoc-typehints 4f4f43d | detected | detected | 48 / 26 | 179 s |
| **Total** | **9 / 10** | **6 / 10** | 1,421 / 822 | |

Both detected 6, only the agent alone 3, only the agent with dyetb 0, neither 1. An exact sign test on the 3 pairs that
differ gives p = 0.25: no evidence that dyetb helps, and none that it harms. The rule for going on to 40 bugs
asked for a lead of at least 2 for dyetb and at most 7 of 10 for the agent alone. Neither held, so we stopped.

**Problems with the method.** These limit what the result can say, in either direction.

1. **The baseline was at the ceiling.** With 9 of 10 found by the agent alone, dyetb could have led by 1 at most. This pilot could
   not have shown the benefit it was looking for.
2. **dyetb's waiting time counted against the agent's budget.** Each session had $0.80 and 30 minutes, and time spent waiting for
   any command was charged at $0.008 a minute. The sessions with dyetb took twice the wall time (11,164 s against 5,628 s) and
   wrote 42% fewer tests. In the three bugs only the agent alone found, commands calling dyetb took 60% to 86% of the session. That
   may be why they were missed. We formed that explanation after seeing the results and have not tested it.
3. **It ran the full check, not a scoped one.** `dyetb check` mapped the coverage of existing test files, ran their tests three times
   to screen for flaky ones, and looked for wider evidence, all before or beside judging the new tests. An agent that wants to know whether
   the tests it just wrote notice a break needs little of that.
4. **It ran an old version.** The sessions used a development version from before recorded test runs could be used as an index, and
   with two faults, fixed since, that could report a caught break as missed ([changelog](CHANGELOG.md)). We replayed all 43 findings
   the agent was shown: 4 were false for that reason, all 3 in attrs (the break stopped a test file from importing, so no test ran) and
   1 of 7 in wcmatch (only subtests failed). None of the 4 led to a verified test. The agent found the attrs bug anyway and missed the wcmatch one;
   one false finding in seven does not explain that miss. More of the 43 were judged by part of the suite when the time ran out, and an existing test
   not yet run would have caught them; the report calls those "not certain".
5. **It was small.** Ten bugs, one session per arm, one model, small libraries whose suites run offline in minutes. How much the same
   agent varies from run to run was not measured.

**What else it showed.** Mutation score did not track bug detection. Over the 8 bugs with a score, the tests caught
84% of dyetb's breaks before, 91% with the tests of the agent alone and 93% with those of the agent with dyetb, which found fewer bugs.
For 3 of the 10 bugs, at least one break dyetb can make at the fixed lines was tied to the real bug (the bug's own regression test fails on it,
the existing suite does not): 20 of 76 breaks. dyetb tried none of these 20 in a ten-minute check. In all five missed
sessions an added test ran the fixed line and did not check the behavior that had been wrong.

Model spend was $12.12 for the 20 sessions ($6.45 alone, $5.68 with dyetb). Until a fairer study says otherwise, treat dyetb as a way to
see which changes your tests do not notice, not as a proven way to better tests or fewer bugs.

## mutmut comparison

In an exploratory run on the first ten repositories of the second study, mutmut 3.10.0
targeted files changed across three commits with a ten-minute cap. It ran on four
repositories, two of which hit the cap. Setup or baseline test failures blocked six.
dyetb ran on all ten with a separate budget per commit. Of 132 mutmut survivors on
changed lines, 13 of 15 sampled could be checked and all 13 held up.
The scope and budgets differed. This comparison cannot establish speed, recall or superiority.

## Reproduce the reminder example

Install dyetb as described in the [quick start](README.md#try-it-locally).
From the repository root, copy the example to a temporary directory to keep the original intact.

```sh
demo=$(mktemp -d)
cp -R examples/p5/reminder "$demo/"
cd "$demo/reminder"
dyetb check --all --tasks .dyetb/tasks
```

Exit 1 is expected. Read the task for the removed database commit. Save this test as
`tests/test_restart.py` in the copy.

```python
import sqlite3
from datetime import date
from unittest.mock import Mock

from expiry_reminder import SCHEMA, send_reminders


def test_restart_does_not_send_a_second_reminder(tmp_path):
    db = tmp_path / "reminders.db"
    today = date(2026, 1, 1)
    smtp = Mock()
    first = sqlite3.connect(db)
    first.executescript(SCHEMA)
    first.execute("INSERT INTO users VALUES (1, 'Ada', 'ada@example.org')")
    first.execute("INSERT INTO subscriptions (user_id, expires_on) VALUES (1, '2026-01-08')")
    first.commit()
    send_reminders(first, smtp, today)
    first.close()

    second = sqlite3.connect(db)
    send_reminders(second, smtp, today)
    second.close()
    smtp.send_message.assert_called_once()
```

```sh
dyetb verify 20ec25a653bb tests/test_restart.py
```

The check should report two passes on the original and two failures on the mutation.
Use the ID from the generated task if the example changes.

## Production study

Start by [observing every PR](OBSERVATION.md). To estimate impact, randomly assign
eligible PRs to silent observation or actionable feedback, keeping the agent budget
and follow-up window consistent. Count PRs once across revisions. Report missing
verdicts, independently confirmed regressions per merged PR, compute and review cost,
and tests judged unnecessary under a predefined rubric. Reviewers should be blind to
assignment. Observation alone cannot establish a reduction.

**Reporting template only. No production results yet.**

> Across N autonomous pull requests, escaped regressions changed by X%, development cost by Y% and tests judged unnecessary by Z% (each with its interval, whichever way it went).
