# What dyetb has measured

Two development studies covered **175 commits in 37 distinct public Python repositories**.
These were historical commits. We have no measured production PR count or estimate of regressions prevented.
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

> Across X autonomous pull requests, dyetb reduced escaped regressions by X%, increased development cost by Y%, and reduced unnecessary test generation by Z%.
