# dyetb: tests your tests

`dyetb` breaks your code on purpose, one small change at a time, and tells you where no test noticed. It is for Python projects tested with pytest.

> **What check measures.** A mutation shows whether tests detect a specific change. To check expected behavior, supply an [independent requirement](../INTENT.md).

**Status:** version 0.1.0, a preview. `dyetb check` is the main command. `dyetb keep` and `dyetb audit` are experimental.

## Observe and review

See the [observation guide](../OBSERVATION.md) for the read-only GitHub workflow, sampling, independent requirement checks, local feedback and PR outcomes. The existing Action mode `check` posts comments. Choose `mode: shadow` for measurement only.

## `dyetb check`

```
dyetb check [PATH] [--base REF] [--all] [--budget 2m] [--json FILE] [--full] [--coverage-data FILE] [--no-cache]
dyetb mark ID not-useful [--reason TEXT]
```

1. **Changed lines only.** By default dyetb looks at the lines changed against the merge base with your main branch, or against the last commit when you are on the main branch. `--base` picks another reference. `--all` treats every line as changed, for code with no history.
2. **Lines no test runs.** These are listed and not broken. A test that runs them is the first thing to write.
3. **At most one break per line.** dyetb runs only the tests that run that line, each by name. It writes the break into a private copy of your repo, never into your files.
   - **Which tests.** dyetb does not run your whole suite to find out which tests run a line.
     - **First pass (narrow).** It reads the imports and maps only the test files that import the changed module directly.
     - **"A test noticed" from the narrow tests stands.** It is safe however few tests ran.
     - **"No test noticed" and "no test runs this line" are never reported from the narrow tests alone.** Each is checked again against a wider set:
       - test files that import the module directly or through other modules;
       - test files that import no project module at all (they may reach it through `importlib` or a plugin);
       - tests that existing coverage shows running the line.
     - **Imports by name count when dyetb can read the name.** `importlib.import_module` and `__import__` with a string, a loop over a list or tuple of strings (a package `__init__.py` that imports its modules from a list), a module-level name bound to one, or a `pytest.mark.parametrize` list, joined with an f-string or `+`, count as importing each module named. An import by a name dyetb cannot read (one built from configuration, say) is named in the report with its file and line (`dynamic_imports` in the JSON). A finding in a file such an import could load is "not certain" while a test file that makes that import was not mapped in the check.
     - The wider set is tried in this order: test files named after a changed module (`test_totals.py` for `totals.py`), then by import distance.
     - If the budget ends before that check is done, the finding says "checked against the tests in N of M test files".
     - Every report gives the counts before and after the wider check. The difference is how much the narrow pass alone would have got wrong.
     - `--full` maps every test instead.
   - **Existing coverage.** `--coverage-data FILE` uses a coverage data file with per-test contexts (for example from `pytest --cov --cov-context=test`) instead of building the map.
   - **Cache.** The map and the flaky-test screening are cached in `.dyetb/cache/`. `--no-cache` turns the cache off.
     - **Same code:** a second run on the same code (same files, same installed packages) skips both.
     - **A new commit** redoes only what its changes touch. The map is kept per test file and is used again only if every source file its tests ran is unchanged, and so are the modules the test file imports and the package `__init__.py` files on the way to all of those. A file added to a shared folder, or changed but not run or imported by that test file, leaves its map valid. A new module is noticed through the `__init__.py` or module that imports it, which changes too. The test file itself, its `conftest.py` files and the pytest configuration must be unchanged too. A test's screening is used again if its own file, its `conftest.py` files and the configuration are unchanged, and only if it passed every screening run. A test that was set aside is always screened again.
     - **The risk.** A test can change because of a source file it never ran or imported: for example a module loaded by name (an entry point, a plugin path in configuration, a folder scanned with `pkgutil` with no `__init__.py` change), or a call made through dynamic dispatch. A test can also turn flaky because of a source change while its own file stays the same.
     - **What covers it.** Every break is judged by running the tests on the new code. A test that catches a break is run again on unchanged code, and is set aside if it fails there. Before dyetb reports that no test noticed a break, the tests behind that verdict whose screening came from an earlier commit are screened again on this commit.
     - **What is not covered.** A changed line can be wrongly reported as one that no test runs, when the only test that now runs it was mapped on an earlier commit, and none of the files it ran or imported then has changed.
   - **Nothing to break.** If no changed line can be broken (lines outside every function, version strings, lines the filter skips), dyetb says so and stops before building anything.
4. **Code not worth a test is skipped before any break is made.** Examples are logging, printing, progress-bar updates, sleeps and timeouts, flag definitions, text and messages, `if __name__ == "__main__":` and debug-only code. A progress-bar call such as `bar.update()` is skipped only when `bar` can be traced in the same file to a `tqdm` call (or a known equivalent), never by its name. All the rules are in one readable file, [`dyetb/filter_rules.py`](dyetb/filter_rules.py), and each one says where it comes from.
5. **Report.** Each break no test noticed is shown in plain words: file, line, what was changed, and that no test noticed. With `--json` you also get the full record, including which test caught which break.
6. **Exit code:** `0` means every break tried was noticed, `1` means findings, `2` means dyetb could not run (for example, pytest crashed while collecting the tests), `3` means the check did not finish and nothing was found: the budget ran out (setup, breaks or the wider check), or the disk or memory did, or the job was stopped (see [When disk, memory or time runs out](#when-disk-memory-or-time-runs-out)), `4` means nothing was judged: no break was tried for another reason (for example, no test runs the changed lines), or nothing was found but some lines were not judged (a test that runs the line is unreliable, see point 11; or a test file that imports the code failed to collect, see point 12). dyetb never exits `0` when no break was tried. A CI job can choose whether to fail on `1` and `4`.
7. **Feedback.** `dyetb mark ID not-useful` hides a finding in later runs. Marks are stored in `.dyetb/marks.jsonl`; commit the file to share marks with your team. To skip a whole family of calls, add patterns to the configuration (point 13), for example in `pyproject.toml`:
   ```toml
   [tool.dyetb]
   arid_calls = ["myapp.audit.*"]
   ```
8. **Budget.** `--budget` limits the whole command, setup included. dyetb keeps 2% of it (at least 1 s, at most 30 s) for finishing after the last run is stopped, so the whole command ends inside the budget.
   - Each phase is printed to stderr as it starts, with the elapsed time (`--quiet` hides this).
   - If setup does not finish, dyetb says so, says where it stopped, and exits `3`. The finished parts are cached, so the next run continues from there.
   - If breaking runs out of time, dyetb reports how many breaks it tried out of how many were possible.
   - Every pytest run is cut to the time left. A break the budget cuts short is "not tried", never a verdict, and its line is listed apart from lines no test runs.
9. **Monorepos.** A subproject is a folder with its own pytest configuration (for example `svc_a/pyproject.toml`), or with its own project file (`pyproject.toml`, `setup.py`, `setup.cfg`) and no pytest configuration above it. Each subproject's tests are collected and run in a pytest process of their own, with their own settings, as when pytest is started inside the subproject. So two subprojects' `tests/test_api.py` without `__init__.py` do not clash, and `from conftest import ...` finds the subproject's own conftest. Every file and test is named from the folder dyetb was given. `dyetb check svc_a` checks one subproject. `dyetb audit` runs one subproject at a time.
   - **Not covered by detection:** pytest starts in the folder dyetb was given, with the command `python -m pytest`. Tests that need to start in their subproject, or need options your Makefile or CI passes, need the configuration (point 13).
10. **Logs on failure.** When dyetb exits with `2` or more, or stops with an internal error, it keeps its logs (one line per pytest run, the full output of runs that went wrong) and prints where they are. The copy of the repo is removed.
11. **Unreliable tests are named, never hidden behind "no test noticed".** A test that catches a break and then fails on unchanged code is set aside (point 7 under "Where dyetb differs from those papers"). Tests that depend on test order behave this way: run alone, they fail. If a test that runs a line was set aside while a break of that line was judged, and no other test caught the break, the line is listed as "not judged: a test that runs this line is unreliable", with the test named. Judging one break stops after 5 tests have been set aside, and that break is not judged either.
12. **No test file is dropped silently.** If a test file that imports the changed code is not collected, the report says how many, names each one and gives the reason: the collection error pytest gave, or that the repo's pytest configuration leaves it out (`testpaths`, `python_files`, `norecursedirs`, `collect_ignore`). A file that failed to collect might notice a break, so no line of a changed module it imports is reported as "no test noticed" or "no test runs": those lines are listed as "not judged: a test file that imports this code failed to collect". A file the repo's pytest configuration leaves out on purpose is listed but does not block judging, since the repo does not run it either. Breaks other tests caught stay caught.
13. **Configuration (optional).** With no configuration dyetb detects everything itself, and the report says what it detected in one line (`Setup detected (no dyetb configuration): ...`). To set it yourself, use `[tool.dyetb]` in `pyproject.toml`, or a `.dyetb.toml` file with the same keys at the top level, in the folder dyetb is given. Configuration wins over detection.
    ```toml
    # .dyetb.toml (in pyproject.toml: [tool.dyetb] and [[tool.dyetb.roots]])
    source = ["svc/pricing"]          # the code to check

    [[roots]]                         # a test root: its tests run in a pytest process of their own
    path = "svc"
    command = ["python", "-m", "pytest", "--rates", "data/rates.json"]   # default: python -m pytest
    cwd = "svc"                       # the folder pytest starts in (default: the folder dyetb was given)
    ```
    - **`source`:** folders or files. A changed `.py` file outside them is listed as "outside the configured source paths, not checked". Inside them, every `.py` file counts as code unless its name is a test file's (`test_*.py`, `*_test.py`, `conftest.py`), whatever folder it is in. A source folder with no `__init__.py` is put on the import path.
    - **`roots`:** each root's tests are collected and run in a pytest process of their own. When roots are given, only test files under them are used. A test file elsewhere that imports the changed code is listed as "under none of the configured test roots", and does not block judging.
    - **`command`:** a list, or one string split as a shell would. `python -m pytest ...` runs with dyetb's own Python, and its extra arguments are passed to every run. Any other command (for example the `pytest` script) is run as given. Each run then starts a new process (no fork server). That command's Python needs pytest and coverage, and dyetb's folder is put on its `PYTHONPATH`.
    - **`cwd`:** the folder pytest starts in. Files and tests are still named from the folder dyetb was given.
    - `arid_calls` and `disable_rules` (point 7, and the filter rules) go in the same place.
    - **`test_timeout`:** seconds a test may run in the coverage map and the screening runs (default 120; `0` for no limit; `--test-timeout` overrides it). A test that runs longer is stopped, set aside as "timed out" and listed in the report (`timed_out` in the JSON), and the run goes on with the next test. dyetb first interrupts the test; if it is still running 10 s later (it caught the interrupt, or is stuck where none reaches it), dyetb ends that pytest process and runs the tests it had not reached in a new one. A test the map run stopped is not screened again. Runs on a break keep their own time limit, from the tests' measured times.
    - An unknown key, a path outside the folder or missing, or both files at once stops dyetb with exit `2` and says which. `dyetb audit` (experimental) cannot use roots with their own folder or command yet, and says so.

## Using dyetb from an agent

```
dyetb check --tasks .dyetb/tasks [PATH] [--base REF]      # one task per finding: .dyetb/tasks/<id>.md and <id>.json
dyetb verify ID TEST_FILE [--path PATH] [--budget 2m]     # does this new test catch that finding's break?
dyetb verify --all .dyetb/tasks                           # every task whose suggested test file exists
dyetb mark ID not-useful --reason "..."                   # no test can tell the two versions apart
```

The loop:

1. Run `dyetb check --tasks .dyetb/tasks`. Each finding gets a task file.
2. Hand one task to the agent. It says where the break is (as a diff), which tests ran the line and still passed, and the goal: write a new test that passes on the current code and fails with the diff applied, without editing existing tests or source.
3. The agent writes the test in the suggested file and runs the `dyetb verify` command from the task.
4. `verified` (exit 0) means done. Otherwise the output says which half failed: the test fails on the current code, or it still passes with the break applied. The agent changes its test and verifies again. If no test can tell the two versions apart, the agent writes no test and runs the task's `dyetb mark ID not-useful --reason "..."` instead.
5. `dyetb verify --all .dyetb/tasks` gives the summary: verified, not verified, no test yet, marked not useful.

- **What verify does.** It runs the test file twice on the current code, then twice with the finding's break applied, in a private copy of the repo. It never touches your working tree. "Verified" needs every test in the file to pass on the current code, and the file to fail with the break, both times. The same test must fail during the test call on both mutated runs. Skips, fixture errors, collection changes, crashes and timeouts cannot verify a repair. Review the failure reason since application exceptions can also fail a test.
- **Budget.** Each task has a hard budget, 2 minutes by default (`--budget`). If it runs out, verify exits `3` and gives no verdict.
- **Same setup as `check`.** Verify uses the same configuration and test roots (point 13). A test file under none of the configured roots cannot be verified, and verify says so.
- **Stale tasks.** A task records a hash of the file it breaks. If that file has changed since, verify refuses (exit `2`), because the break might no longer land on the same code. Run `dyetb check --tasks` again.
- **Marked tasks.** A finding marked not useful (`dyetb mark`, point 7) is hidden by later checks, but its task files stay in the task folder. `verify --all` counts it under "marked not useful", with the reason, and does not run a test for it.
- **Exit codes:** `0` verified, `1` not verified, `2` could not run, `3` budget ran out. With `--all`, the exit is `0` if every task with a test verified (and at least one task verified or is marked), `1` if any did not, and `4` if no task has a test yet and none is marked.
- **No model calls.** dyetb writes the tasks and checks the tests; the agent is yours. Keep `.dyetb/tasks/` out of version control.
- Every finding's task text is also in the JSON report (`findings[].task`), and the GitHub Action's comment shows it, collapsed, under each finding.

To paste into your agent instructions (`AGENTS.md` or `CLAUDE.md`):

```markdown
## Tests for dyetb findings
- `dyetb check --tasks .dyetb/tasks` lists changes no test noticed; each task in `.dyetb/tasks/<id>.md`.
- For a task: add one new test file (the suggested path) that passes on the current code and fails
  with the task's diff applied. Never edit existing tests or source to make it pass.
- Run the task's `dyetb verify` command. Done only when it prints "verified" (exit 0).
- If it says the test fails on the current code, fix the test's expectation. If it says the test
  still passes with the break, assert on what the broken line changes.
- If no test can tell the current code from the code with the diff applied, do not write a test:
  run `dyetb mark <id> not-useful --reason "<one sentence why>"` (the task gives the command).
```

### Only the tests written for a change (`--tests`)

```
dyetb check --base main --tasks .dyetb/tasks --tests tests/test_new.py [MORE_FILES]
```

For the loop of an agent that has just written tests: the changed lines are broken and **only the named test files** are run. No coverage map, no
screening of other tests, no wider check, nothing stored. The named files run once on unchanged code, with coverage to see which test runs which line,
then against each break. A test that catches a break must pass again on unchanged code and catch it a second time, as in every check.

- A break they miss is reported as **"the tests for this change do not notice"**. It says nothing about the rest of the suite, which was not run.
- Changed lines the named tests do not run at all are listed too.
- With an [index of recorded runs](../docs/contract/README.md) (`.dyetb/index.sqlite`, or `--index PATH`), each of these also says how many *other* tests
  are recorded as running that function, with examples. The index knows functions, not lines, and running is not checking: it says where to look before
  writing a duplicate, not that the line is protected.
- The task names the change's own test file, and `dyetb verify ID tests/test_new.py` accepts it only if a test in it fails on the break.
- Exit codes are those of `check`; `2` when a named file does not exist or the named tests cannot run.
- `--tests` takes every word after it, so put PATH before it.

## `dyetb keep` (experimental)

```
dyetb keep path/to/test_new.py [--path REPO] [--budget 5m] [--json FILE]
                             [--model-cmd CMD --concern TEXT]
```

`dyetb keep` keeps a new test only if two things hold:
- it passes on the real code, 5 runs out of 5;
- it catches at least one break that no existing test catches.

If the test is rejected, `dyetb keep` says which of these reasons applies:

| Reason | What it means |
|---|---|
| **does not collect** | pytest cannot import the file or finds no test in it. |
| **fails on the real code** | Either the test is wrong, or it has found a real bug; a person decides which. |
| **flaky** | Its result changes between identical runs. |
| **interferes** | It fails, or makes existing tests fail, when run together with them. |
| **catches nothing** | It notices none of the breaks in the code it runs. |
| **adds no new catching power** | Every break it catches, an existing test already catches. This is advice: the test passes, and you may still keep it. |

On every rejection, `dyetb keep` lists the breaks no test catches yet in the code the test runs, so an agent or a person can aim the next try at one of them. When the test is kept, it lists the breaks only this test catches.

1. **Breaks.** Every break the operators can make on the lines the new test runs, not only one per line, since the new test may be aimed at any of them. The same filter rules as `dyetb check` apply.
2. **Existing tests that are flaky are set aside.** Each existing test is run three times on the unchanged code before anything is broken, and one whose result is not "passed" in every run is not used to judge a break.
3. **A kept test is not proof that it is right.** It passes now and would notice at least one change that no existing test notices. dyetb does not check that its assertions are correct; a person should.
4. **Model mode (optional, off by default).**
   - `--model-cmd` names a command that answers dyetb's requests in JSON. `scripts/anthropic_model.py` is one for the Anthropic API.
   - The model writes one realistic fault per function the test runs. It also judges whether surviving breaks behave exactly like the original; a break is treated as equivalent only on a clear "yes".
   - The model can only label breaks. It can never make dyetb keep a test.
   - dyetb works fully without a model.

### The agent hook (opt-in, off by default)

Nothing here is switched on unless you set it up:

```
dyetb hook settings      # prints the hooks block to add to .claude/settings.json
dyetb protect            # opt-in: make existing .py files read-only
dyetb protect --undo     # restore the permissions dyetb protect changed
```

`dyetb protect` writes each file's original permissions to `.dyetb/protect-journal.json` before changing it. If it is interrupted (Ctrl-C or SIGTERM), it restores what it changed before exiting. If it is killed outright, `dyetb protect --undo` restores everything it recorded.

The hook has two parts:
1. **Before the agent writes a file** (`dyetb hook pre`): the agent may not change a file that existed when the session started. Each attempt is denied and counted in `.dyetb/protected-attempts.jsonl`. Files the agent creates stay editable.
2. **After the agent writes a test file it created** (`dyetb hook post`): `dyetb keep` runs on it. A kept test's report goes to the agent as context. A rejection goes back as feedback, with the breaks it could aim at.

The hook cannot see writes made through shell commands. Use `dyetb protect` (read-only files) as well.

## `dyetb audit` (experimental)

```
dyetb audit [PATH] [--budget 10m] [--json FILE] [--sample | --no-sample]
```

One report on the whole suite, in six lines. **Findings only, never a score:** no percentage or grade appears. Google found that whole-codebase scores were not something developers could act on (TSE §2; SEIP §2.2). Each line shows at most ten findings; the rest are in the JSON. Files are visited most recently changed first, so the code someone is working on is looked at first, and the report says how far down that order the budget reached.

1. **Code no test would notice breaking.** One break per line, as in `dyetb check`, on lines that reliable tests run.
2. **Code that only looks tested.** A function's body is replaced by a default value (`pass`, `None`, `0`/`1`, `True`/`False`, `""`/`"A"`, an empty container) and no test fails. This follows Vera-Pérez et al. (§2.2, Table 1, exclusions §3.3); the Python mapping is dyetb's own. Their own developers judged only 30% of such methods worth more testing (§4.4), so treat this line as hints.
3. **Tests that catch nothing, or only what another test catches,** among the breaks tried in lines 1 and 2. Every test that runs the broken code is run on every break, so the record is complete. Tests that catch exactly the same breaks are shown as one group.
4. **Flaky tests:** listed when any of these happens:
   - the result changes across three identical runs;
   - the test fails in any of three more screening runs (the same safeguards as `dyetb check`);
   - the test fails on unchanged code right after catching a break.
5. **Tests that need the outside world,** and the lines that run only when it is reachable. This uses dyetb's isolation instrument (`dyetb_isolation`).
6. **Cost:** the slowest tests, and the time spent sleeping.

**Large suites are sampled.** `--budget` limits the whole command. audit first times one run of the whole suite.
- If seven such runs (three traced, one unplugged, three screening) would not fit in half the time left, it samples:
  - it draws source files in a seeded order and takes the test files that import them, until the time fits;
  - the report says how many source files, lines with code and tests were sampled, out of how many, and says nothing about the rest.
- `--sample` and `--no-sample` force the choice.

**Zero setup:** dyetb runs pytest with the repo's own configuration and finds the code to measure by itself: the top-level packages and modules that are not tests, including a `src/` layout.

**Not from Google or Meta:** audit lines 1, 3, 4 and 6 are dyetb's own. Line 2 follows Vera-Pérez et al. Line 5 is dyetb's isolation instrument.

## GitHub Action

The action runs `dyetb check` on a pull request's changed lines and posts the report as one comment, updated in place on every run. **Report only:** findings never fail the job. The job fails only if dyetb itself could not run (for example, the test suite does not start), and the comment then says why.

Copy this file to `.github/workflows/dyetb.yml`. It runs when a pull request has the label `dyetb`, and again on each new commit while the label is on.

```yaml
name: dyetb
on:
  pull_request:
    types: [labeled, synchronize, reopened]
permissions:
  contents: read
  pull-requests: write
concurrency:
  # a "labeled" event for any other label gets its own group, so it cannot cancel a running check
  group: dyetb-${{ github.event.pull_request.number }}-${{ (github.event.action == 'labeled' && github.event.label.name != 'dyetb') && github.run_id || 'check' }}
  cancel-in-progress: true
jobs:
  dyetb:
    if: contains(github.event.pull_request.labels.*.name, 'dyetb') && (github.event.action != 'labeled' || github.event.label.name == 'dyetb')
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - uses: pmikal/dyetb@ef73b5e3ee5b0c6a471c01f8c336b2c12047d692
        with:
          budget: 20m
```

The 30-minute timeout leaves room for setup after a 20-minute budget. Do not run it on `pull_request_target`: that event runs the pull request's code with a write token. On `pull_request`, a fork's token is read-only, so no comment can be posted; the report is still in the job summary and the artifact.

**Inputs** (all optional)

| input | default | what it does |
|---|---|---|
| `base` | the pull request's base | ref or commit to compare with; a branch name or sha the shallow checkout lacks is fetched |
| `budget` | `20m` | dyetb's `--budget`; setup (Python, dependencies) is not counted |
| `stop-before` | warm: 10% of the budget | stop the work this long before the budget ends, so the cache save always runs (`--stop-before`) |
| `map-share` | `40` | the share of a check's budget, in percent, it may spend on the coverage map (`--map-share`) |
| `jobs` | the runner's CPUs | worker processes for the coverage map and the screening runs (`--jobs`) |
| `python-version` | `3.12` | set up with `actions/setup-python`; empty uses the Python on `PATH` |
| `pytest-args` | none | extra pytest arguments for every pytest run dyetb makes (through `PYTEST_ADDOPTS`) |
| `path` | `.` | the project folder (its tests and pytest configuration), for a monorepo |
| `install` | `auto` | `auto`: `pip install -r` each `requirements*.txt`, else `pip install -e .`; `none`; or a shell command |
| `mode` | `check` | `warm` fills the cache. `shadow` observes without posting. |
| `sample` | `100` | Shadow only. Percentage of PRs to measure. |
| `details` | `false` | Shadow only. Upload a separate detailed report containing private code. |
| `no-fork` | `false` | Shadow only. Force fresh processes from the start. Otherwise dyetb automatically stops using the fork server if a clean test fails only there. |
| `intent` | empty | Shadow only. Requirements manifest relative to the project. |
| `group` | `observation` | Shadow only. Experiment label, also accepts A through D. |
| `feedback` | `false` | `true`: reactions on findings become marks (see below) |
| `cache` | `true` | restore and save the map and screening cache. Shadow mode only restores. |

**The comment** opens with one line that says what happened. When the cache was cold or partial and nothing was judged, it says that first ("Cold cache, nothing judged"), so an empty result is not read as "no weak tests". Otherwise it is one of:
- the findings, each with its id;
- no findings;
- the budget ran out, which is not a pass;
- no break was judged, and why: nothing outside tests changed, no changed line can be broken, or no test runs the changed lines;
- breaks not judged because a test that runs the line is unreliable, naming the tests;
- dyetb could not run, with the reason.

The JSON report, the text report, dyetb's progress log and, after a failure, dyetb's kept logs are uploaded as an artifact. The outputs are `exit-code`, `findings` and `report`.

**The base.** On a pull request, the default base is the first parent of the merge commit that `actions/checkout` checks out. The event's `base.sha` is not used, because GitHub does not update it when the base branch moves, while the merge commit already contains the newer base. Diffing against the old sha would count the base branch's newer changes as part of the pull request.

**Cache.** The map and the screening results are kept with the Actions cache. The key is dyetb's cache format, the OS, the Python version, the path and the run, not dyetb's version (see "Cache compatibility" below), and a run restores the newest earlier cache for the same prefix. A pull request run restores its own pull request's cache first, then the base branch's. Entries are keyed on file content, so a new commit redoes only what its changes touch:
- test files that ran a changed file are mapped again;
- tests whose own files changed are screened again.

**Warm-up.** A second workflow builds the full map and the screening for `main` and saves them to the cache. Pull request runs restore it and redo only what changed. It is report only and never breaks code. `dyetb warm` is the same thing on the command line.

Warm mode reports its progress in the job log as it goes:
- each phase (collecting, coverage map, flaky screening) as it starts and ends, with the elapsed time;
- the coverage map in test files done of the total, at every 5% and at least every 2 minutes;
- each screening run (run 1, 2 and 3), in tests done of the total.

The Action's warm mode runs in two steps: the coverage map (`dyetb warm --stop-after map`), then the screening (a second `dyetb warm`, which reuses the map). It saves the cache after each step, also when a step fails or the job is cancelled, so a job stopped during screening keeps its whole map. The `budget` input covers both steps: the screening step gets what the map step left.

The step's summary goes to the job log and to the job summary page, with the cache status. When the budget ends first, the summary says what was finished, what remains, and an estimate of the time still needed, labelled as an estimate. The finished parts are saved, and the next warm-up says it is resuming and how much was already done. `dyetb cache-status` shows the same on the command line: how complete the cache is for the current commit (map and screening, as counts and percent) and how old it is.

### First install

Run the warm-up once by hand before relying on pull request runs. Without it, the first pull request runs build the map and the screening themselves and can spend their whole budget on it. In the repository's Actions tab, open the warm-up workflow and use **Run workflow**. The manual run takes a long budget (300 minutes by default, set in the form). Read the job summary page when it ends.
- If it says the warm-up is complete, the cache is ready.
- If the budget ended first, run it again: it continues where the last run stopped.

After that, the nightly run and each push to `main` only update what changed: test files that ran a changed file are mapped again, and tests whose own files changed are screened again.

```yaml
name: dyetb warm-up
on:
  push:
    branches: [main]
  schedule:
    - cron: "17 3 * * *"
  workflow_dispatch:          # first install: run it once by hand, with a long budget
    inputs:
      budget:
        description: Time dyetb may spend. The first warm-up of a large suite needs a long one.
        default: 300m
permissions:
  contents: read
jobs:
  warm:
    runs-on: ubuntu-latest
    timeout-minutes: 345      # GitHub-hosted jobs stop at 360; the budget does not include setup
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: pmikal/dyetb@main     # pin a reviewed commit SHA
        with:
          mode: warm
          budget: ${{ inputs.budget || '100m' }}   # the manual run's input, else 100m
```

### Large repositories

**Parallel mapping.** The coverage map runs its batches of test files in several worker processes at once, by default one per CPU the runner gives dyetb. Set the number with `--jobs N` (`dyetb check` and `dyetb warm`), the `DYETB_JOBS` environment variable, or the Action's `jobs` input. `--jobs 1` maps one batch at a time, as before. Each worker runs pytest in its own copy of the repo, so tests that write files inside the repo do not meet. The workers' copies are made at the same time, while the first batch already runs in the main copy. Pytest runs in a worker's copy have `DYETB_WORKER` set to the worker's number, 1 and up. In the main copy it is not set, so treat a missing value as 0. Tests that share something outside the repo, such as one database, can use it to pick their own, like `PYTEST_XDIST_WORKER` under pytest-xdist. If they cannot, use `--jobs 1`. A batch holds at most 20 test files, so a run the budget stops loses at most one batch per worker. The results are merged in batch order. With the same batches, the map is the same however many workers built it. The report's `map.digest` lets you compare two maps: it covers which tests run which lines, test outcomes and lines run only at import, without timings. Tests that leave files outside the repo, for example in the home folder, can still make a line run or not depending on which test ran first, and so on the batch order.

**Parallel screening.** With more than one worker, the three flaky-test screening runs run at the same time, each in its own copy of the repo. Each run is still one pytest process with every test it screens, as with one worker, so the tests set aside do not depend on the number of workers. Screening then takes about the time of one run instead of three. It runs one at a time when there is one worker, or when a run is short (under 20 s) and no worker copies exist yet, since making a copy can take longer than the run. A run the budget stops is lost, and finished runs are kept, as before. The warm-up's `screening` in the JSON has `parallel`, the number of runs that ran at once.

**Cache state.** Every `dyetb check` result states how much of the coverage map it needed was in the cache when it started:
- complete;
- partial, with the percent of the test files it needed that were mapped earlier;
- cold, when none were;
- off (`--no-cache`);
- not needed, when no test had to run.

The state is the line `Cache: ...` in the text report and `cache_state` in the JSON, and the Action's comment and shadow records carry it too. With a cold or partial cache and nothing judged, the first line says so: `dyetb check: cold cache, nothing judged. This is not "no weak tests": ...`. That is what a pull request run sees before the first complete warm-up: it spends its budget building the map and judges nothing.

**Save before the limit.** A warm-up that ends on its budget keeps its progress. Every test file mapped and every screening run finished is in the cache, and the next warm-up continues from there. That only helps if the cache is saved, and the save is a step after dyetb in the same job. So `dyetb warm` stops its work `--stop-before` before the budget ends: by default 10% of the budget, given in minutes (`--stop-before 20`) or with a unit (`--stop-before 90s`). It then exits 3 and says it stopped early so the cache can be saved. Give the job a `timeout-minutes` above the budget plus setup. GitHub-hosted jobs stop at 360 minutes, and a job cancelled at its time limit runs no save step. With the example's 300-minute manual budget, the work stops by 270 minutes. A pytest run the stop cuts short loses only its own batch, at most 20 test files. `dyetb check` has the same option and keeps its small margin by default (2% of the budget, 1 to 30 s). Every phase checks the budget, not only the pytest runs: reading the changed files and the imports, choosing tests, finding the statements of the changed lines, crediting lines that run at import, preparing and narrowing the screening, and choosing the breaks. When the budget ends in one of them, dyetb stops there, exits 3 and names the phase (`budget_ended_in` in the JSON).

<a id="when-disk-memory-or-time-runs-out"></a>**When disk, memory or time runs out.** `dyetb check` and `dyetb warm` end with a "not finished" result, exit `3`, never with an error and no report:
- **Time.** The budget is checked in every phase; the result names the phase where it ended.
- **Disk.** dyetb watches the free space on the disks that hold its work folder (the system's temporary folder) and its cache. Below 200 MB it stops (`DYETB_MIN_FREE_MB` sets the floor; `0` turns the margin off, and then only a full disk or a failed write stops the run). It removes its copies of the repo first, so there is room for the report, and keeps the logs.
- **Memory.** dyetb stops at 95% of the memory limit (`DYETB_MEMORY_STOP_PCT`; `0` turns it off). The limit is the container's (cgroup) limit, else the machine's memory (Linux only). `DYETB_MEMORY_LIMIT_MB` sets a limit for dyetb and its test processes together, on any system. A test process the kernel stops for memory, and a `MemoryError` in dyetb, end the run the same way.
- **A stop signal.** On `SIGTERM`, which a CI job's time limit or a cancel sends, dyetb stops its test processes and writes the result.

The text says what ran out, in which phase, what was finished, dyetb's peak memory, the largest test process, the free disk at the start and at its lowest, and the time per phase. The JSON has the same in `not_finished` (`reason`: `disk`, `memory` or `stopped`; `phase`; `detail`) and `resources`. A warm-up also writes its status, so `dyetb cache-status` shows how far it got, and the next warm-up continues from the cache. Breaks judged before the stop are counted, not reported as verdicts.

A process killed outright (`SIGKILL`, or the kernel stopping dyetb itself for memory) cannot write anything. For that case `--json` is written at the start of every phase with `"exit": null` and `not_finished.reason: "unknown"` and the phase; the final result replaces it. A JSON file with `exit: null` means the run was killed in that phase. Fixture: `tool/tests/check_resource_case.sh`.

**Save early.** dyetb writes each map entry to the cache folder as soon as its batch finishes, but a job only hands the cache on in a save or upload step after dyetb. A job killed from outside before that step, by a cancelled run, a runner lost or a hard time limit, loses everything since the last save. Two things keep that loss small:
- `dyetb warm --stop-after map` stops once the coverage map is done, before screening, and exits 0. Save or upload the cache, then run `dyetb warm` again: it reuses the map and screens. The Action's warm mode and the sharded example below do this. `dyetb cache-status` then shows the map complete and the screening not started.
- A warm-up resumes from a partial cache. To save at intervals during a long map, run several shorter warm-up steps, each with its own `--budget` and each followed by a save or upload with `if: always()`. Each step continues where the last one stopped, and a kill loses at most the time since the last save.

**Cache compatibility.** A new dyetb version, or another commit of it, reuses an existing cache unless the cache format changed. At start-up, every `dyetb check` and `dyetb warm` says which, in one line:
- `cache reused: <dir> (cache format 5, the same Python and installed packages)`, naming the dyetb that wrote it when that differs;
- `cache empty: nothing stored at <dir> yet`;
- `cache discarded: the cache at <dir> is not reused, because ...`, with the reason.

The reason appears again in the warm-up summary and on the check's `Cache:` line, and in the JSON as `cache.reuse`. A cache is not reused when one of these changed:
- the cache format, a number dyetb raises when what a cache entry means changes (the release notes say when);
- the Python build (`sys.version`);
- the installed packages, by name and version. This includes test dependencies and plugins, and the project itself when it is installed. dyetb's own package is left out.

The line names the packages that changed. The discarded entries stay on disk, and going back to the earlier Python or packages reuses them. Each cache folder records the format, Python and packages of every environment that used it in `cache-info.json`. Within one environment, entries are keyed on file content (next paragraph), so a changed file redoes only what it touches. The Action's cache key leaves out dyetb's version for the same reason: a new release restores the cache already saved.

**pyproject.toml in an entry's key.** Each map entry is stored under its test file, the `conftest.py` files over it and the config files. For `pyproject.toml`, the key leaves out the `[project]` metadata and dependency lists (name, version, description, authors, classifiers, URLs, `requires-python`, `dependencies`, `optional-dependencies`) and `[dependency-groups]`. What those change at test time is the installed packages, and the environment check above covers them. So a version bump or a new dependency pin keeps the map, and the rest of the file still counts: the `[tool.*]` tables pytest and its plugins read, entry points, scripts and the build system. Comments and formatting do not count. This holds only if the job installs the project and its dependencies before dyetb runs, so the installed packages are the ones the tests use. dyetb uses the whole file, as before, when the installed packages cannot be listed, when a test root runs pytest with its own command (another interpreter, outside the environment dyetb sees), or when the file is not valid TOML. The JSON says which, as `cache_key`, and a warm-up's progress names the reason. A cache written by an earlier dyetb is still used: its entries are found under the old key and moved.

**What belongs in the cache key.** The Actions cache key only decides which saved cache a run restores. dyetb then decides which entries in it are still valid. Keep the key prefix to what makes a cache useless anyway: the OS and the Python version, as in the examples. Leave out anything else, above all your own wrapper scripts and workflow files. A prefix that hashes a file finds no earlier cache after that file changes, so one edit to a wrapper throws away hours of mapping. Leave out dyetb's version and lockfiles too: dyetb checks both itself (see "Cache compatibility"), and a cache saved with other packages costs only the restore. The trailing part of the key (`${{ github.run_id }}`) only makes each save unique.

dyetb discards a whole cache when the cache format, the Python build or the installed packages change. Inside a cache, it maps a test file again when one of these changed:
- the test file;
- a `conftest.py` in its folder or any folder above it;
- `pyproject.toml`, `setup.cfg`, `pytest.ini` or `tox.ini` at the root of the path dyetb was given. A change to one of them maps everything again;
- any file the test file's tests ran, any module it imports at module level, or a package `__init__.py` on the way to one of those. A file added to a folder changes nothing by itself.

dyetb does not see options and environment variables: `PYTEST_ADDOPTS`, settings in `.dyetb.toml` (those in `pyproject.toml` count, as above), variables your tests read, or a wrapper script that sets them. If you change one in a way that changes which lines tests run, start a fresh cache: add a fixed word to the key prefix (`dyetb-warm-v2-...`) and change it again next time.

**Several Python versions.** Run dyetb once per interpreter, each in its own environment, and never let one interpreter import another's site-packages. coverage has a compiled tracer built for one Python version. If an older interpreter loads a newer one's coverage, it cannot load the tracer and fails, or runs without it. This happens when one environment's packages are on another interpreter's path. dyetb puts the folder it was imported from on the tests' `PYTHONPATH`, and when dyetb is installed with pip, that folder is the environment's whole site-packages. So a root whose `command` starts another Python sees the first environment's coverage. Two ways to keep them apart:
- **One environment per interpreter.** For each Python, make a virtual environment, install your project, pytest, coverage and dyetb into it, and run that environment's `python -m dyetb`. Give each its own cache folder or Actions cache key: the cache is per Python anyway.
- **dyetb from source.** dyetb is pure Python. Check out its source at a pinned commit and run `PYTHONPATH=<source>/tool python -m dyetb` with each interpreter, after installing only pytest and coverage (and your project) into that interpreter's own environment. dyetb's folder on the path then holds dyetb alone.

In both, a test root's `command` should name the interpreter of the environment that runs dyetb (`python -m pytest`, the default), not another one.

**Test selection on a new commit.** Choosing the tests needs the import graph and the list of tests pytest collects. Both are cached per file, so a new commit redoes only what it touches. The import graph keeps each file's parsed imports by its content (`imports.json` in the cache folder). Collection keeps each test file's collected tests, valid while the file, its `conftest.py` files, the pytest configuration and the modules it imports are unchanged. A new commit collects only the new and changed test files, in one pytest run that skips the others, so the repo's own configuration still decides what is collected. A test file that failed to collect is collected again next time. dyetb collects everything again when there is no earlier collection, when more than half the test files changed, or when the repo collects test files not named `test_*.py` or `*_test.py`. The report's `collection` says which happened, and `timing` gives `import_graph_s` and `collect_s`.

**Mapping budget.** A check spends at most `--map-share` of its budget on the coverage map (default 40%), so a cold or partly invalid cache cannot use the whole budget before the first break. The share counts time spent mapping, the narrow map and the wider maps together, not time since the check started: a long screening or breaking phase leaves the wider map whatever share the narrow map did not use. The JSON's `budget` has `map_spent_s` and `map_allowance_s`. When the share ends, the check judges with the map it has. Lines that only mapped test files reach are judged as usual. In a changed file that an unmapped test file imports, a line no mapped test runs is "not judged: map incomplete", not "run by no test"; the report lists those lines with the unmapped test files, and the JSON has `map_incomplete` (the files, how many were mapped of how many, and whether the share or the budget ended the map; `widening.stopped_by` says the same for the wider map) and `not_judged_map`. Labels and the text name what ended the map: the mapping share or the budget. A break that mapped tests run and do not notice stays a finding, labelled "not certain" (below). A check with lines not judged and no finding exits 3, not 0. A warm-up, a larger `--budget` or a larger `--map-share` ends it. `dyetb warm` has no share; mapping is its work.

**Why entries were not reused.** `dyetb warm` and `dyetb check` say how many of the map entries they looked up were reused, and count every one that was not, with its reason and the files that caused it: `Cache: 109 of 521 map entries looked up were reused (20%). Not reused (412), by reason (files that caused it, entries each): 380 a file they depend on changed or was deleted: pyproject.toml (380), src/app/__init__.py (61), ...; 20 new test files: tests/test_x.py, ...; 12 never mapped before (...): ...`. The reasons:
- a file the entry depends on changed or was deleted: a file its tests ran, a module it imports, or a package `__init__.py` on the way;
- the test file, a `conftest.py` over it or a config file changed (part of the entry's key). For an entry stored by an older dyetb, which kept no record of its key's files, git names the files changed since the cache's last warm-up;
- a new test file, not in the repo at the cache's last warm-up;
- never mapped before: no entry was stored for it (never selected, deferred, cut by a budget, or none of its tests ran);
- stored only with another Python or other installed packages (the start-up line says which);
- the entry is no longer in the cache (a cache restored in part).

The ten files that caused the most entries are named per reason; for the last four reasons the test files themselves are named. A file counts once for every entry it caused. Each test file counts once, at its first lookup in the run. The JSON has the same as `cache_invalidated`: `looked_up`, `reused`, `not_reused`, `by_reason` (per reason: `entries`, `label`, `files` and `top`), and `not_reused_files` with the reason and files of every test file. `entries`, `stored`, `files_changed` and `top` count the stored entries found no longer valid (the first two reasons), as before. A file that tops the list on every commit, such as a version file written at install or a file the build generates, is the usual cause of a cache that rarely survives.

**One count for "mapped".** `dyetb warm` and `dyetb cache-status` count the same thing: test files with a valid entry in the cache. A test file can run in the map and still get no entry, when none of its tests ran (all deselected, its batch crashed, or its test ids differ between collection and the run). Checks then map it again every time. The warm-up then says it finished but the map is not complete, with the same percent `cache-status` gives, and names those files and why. Both also list them in their JSON (`no_entry`).

**Findings from a partial map.** When the budget ends before every test file that imports the changed code was mapped, each finding says so: `Not certain: checked against the tests in 40 of 52 test files that import this code (76% of the map); the others were not run before the budget ended.` It also says how many test files that import the finding's file were not mapped (`; 3 test files that import this code were not mapped`). The JSON has it as `checked_against`, `map_percent` and `unmapped_test_files` on the finding, with `certain: false`, and the Action's comment shows it on the finding's row. The report counts certain and not certain findings apart (`findings_count` in the JSON, and a `Findings: 2 certain, 1 not certain` line), and so does `dyetb summary` over shadow-mode runs (`findings_certain` and `findings_not_certain`; runs recorded before this count every finding as certain). Test files a warm-up deferred and none has mapped yet are stricter: lines they may reach are not judged at all.

**Sizing the first warm-up.** Right after collection, `dyetb warm` prints an estimate, labelled as one, of how long a cold warm-up takes, and the files expected to be slowest. Before any test has run, only counts are known: test files, tests, and how long collection took (each pytest run of the map imports its test files again). So the first estimate is a range, for tests of 0.1 s and of 1 s each. Where the cache has times measured on an earlier warm-up, it adds an estimate from those, and ranks the slowest files by measured time, or by test count times the measured time per test. Once the first batches are mapped, a measured estimate follows: the time per test and the start-up per run measured in this run, projected over the whole warm-up, mapping and screening. Screening runs every test three times, one process at a time, so on a large suite it can take longer than the map. To size a runner and budget before the first night, run `dyetb warm --budget 10m` once and read the measured estimate. The report's `warm_estimate` holds the first estimate.

**Slowest files, and deferring them.** Each finished batch of the map prints its time and its slowest test files. Every warm-up also writes the time of every test file, slowest first, to `<cache>/warm/mapping-times.json` and `.txt`. A file's time is the time its tests took, without start-up. Each file is marked as mapped in this run, mapped on an earlier warm-up, deferred, or not mapped yet (with an estimate where there is a measured time per test to go by). `--times-report PATH` writes a copy, and the Action puts one in its artifact. A first warm-up can leave the heaviest files for later:
- `--defer PATTERN` leaves out the test files that match a path or an fnmatch pattern, for example `--defer "tests/integration/*"`. The option can be repeated.
- `--defer-slowest N` leaves out the N slowest test files not yet mapped, by measured time, else by test count.

Deferred files are listed in the progress, in the summary and in the times report. The cache remembers them until a warm-up maps them: run `dyetb warm` again without `--defer`. Until then, checks do not run them, and lines only they may reach are reported as not judged. A changed file a deferred test file imports gets none of its surviving breaks or lines no test runs reported as "no test noticed" or "no test runs". They are listed apart, naming the deferred files, and the check exits 4 (nothing judged), not 0. Files already mapped are never deferred: they cost nothing.

**Sharded warm-up.** A first warm-up that is too long for one job can be split across matrix jobs:
1. `dyetb warm --shard K/N` maps and screens only the K-th of N parts of the test files.
2. `dyetb warm --merge DIR...` combines the shards' cache folders into `--cache-dir`.
3. One `dyetb warm` without `--shard` then maps whatever no shard finished, for example a shard its budget stopped, and says whether the warm-up is complete.

The split depends only on the commit's collected tests and `--shard-seed` (default 0), so every job of a run computes the same split without coordination. Each test file is in exactly one part, and the parts are balanced by test count. A merge only adds entries: cache entries are keyed on content, so the same key holds the same result in every shard. Parallel mapping (`--jobs`) works inside each shard too. The shards must run with the same Python and packages. If they did not, the merge says so, and only matching entries count.

```yaml
name: dyetb warm-up (sharded)
on:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  shard:
    runs-on: ubuntu-latest
    timeout-minutes: 300
    strategy:
      fail-fast: false
      matrix:
        shard: [1, 2, 3, 4]
    steps:
      - uses: actions/checkout@v4          # pin full commit SHAs here and below
        with:
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - uses: actions/checkout@v4
        with:
          repository: pmikal/dyetb
          ref: <reviewed commit SHA>
          path: .dyetb-src
          persist-credentials: false
      - run: |
          pip install -r requirements.txt        # your project's own install
          pip install ./.dyetb-src/tool
      # the two budgets together (240m) stay inside the job's timeout-minutes
      - run: dyetb warm --shard ${{ matrix.shard }}/4 --budget 160m --stop-after map --cache-dir .dyetb/cache
      - if: always()                           # the map is handed on before screening starts, even when the step
        uses: actions/upload-artifact@v4       # failed or the job was cancelled
        with:
          name: dyetb-shard-${{ matrix.shard }}
          path: .dyetb/cache
          include-hidden-files: true
          overwrite: true
      - run: dyetb warm --shard ${{ matrix.shard }}/4 --budget 80m --cache-dir .dyetb/cache    # screening; reuses the map
      - if: always()                           # a shard stopped by its budget still hands on its progress
        uses: actions/upload-artifact@v4
        with:
          name: dyetb-shard-${{ matrix.shard }}
          path: .dyetb/cache
          include-hidden-files: true
          overwrite: true
  merge:
    needs: shard
    if: always()
    runs-on: ubuntu-latest
    timeout-minutes: 120
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - uses: actions/checkout@v4
        with:
          repository: pmikal/dyetb
          ref: <reviewed commit SHA>
          path: .dyetb-src
          persist-credentials: false
      - uses: actions/download-artifact@v4
        with:
          pattern: dyetb-shard-*
          path: shards
      - run: |
          pip install -r requirements.txt
          pip install ./.dyetb-src/tool
          dyetb warm --merge shards/* --cache-dir .dyetb/cache
      - uses: actions/cache/save@v4            # the shards' work, saved before anything else can lose it
        with:
          path: .dyetb/cache
          key: dyetb-warm-${{ runner.os }}-py3.12-${{ github.run_id }}-merged
      - run: dyetb warm --budget 60m --stop-after map --cache-dir .dyetb/cache
      - if: always()
        uses: actions/cache/save@v4
        with:
          path: .dyetb/cache
          key: dyetb-warm-${{ runner.os }}-py3.12-${{ github.run_id }}-map
      - run: |
          dyetb warm --budget 30m --cache-dir .dyetb/cache
          dyetb cache-status --cache-dir .dyetb/cache
      - if: always()
        uses: actions/cache/save@v4
        with:
          path: .dyetb/cache
          key: dyetb-warm-${{ runner.os }}-py3.12-${{ github.run_id }}
```

Pull request runs restore that cache by its prefix (`dyetb-warm-${{ runner.os }}-py3.12-`), which picks the newest save: the final one, else the map save, else the merged one. The merged cache is saved right after the merge, so a later step that fails (a runner out of memory, say) loses none of the shards' work: the next run restores it and goes on from there. Use the same Python and install in every job.

**Runner memory.** A job runs one dyetb process and up to `DYETB_JOBS` pytest processes (default: the CPUs). dyetb's own memory grows with the coverage map: the tests, times the lines each runs. Measured on one repo (526 test files, 6,538 tests, 2 workers), the largest step was the final warm-up after a merge: dyetb 0.6 GB, the whole job 0.85 GB at its peak. The pytest processes were up to 0.4 GB each there, but that part is your test suite's own and varies by repo. As a rule of thumb, allow about 1.5 GB for dyetb per 1,000 test files, plus what one of your test processes needs times `DYETB_JOBS`. A standard 7 GB runner is then enough for a root of about 1,000 test files. With fewer CPUs, set `DYETB_JOBS` lower to trade time for memory. dyetb versions before this one used several times more on the steps that read the whole map (see the release notes).

**Feedback (optional, `feedback: true`).**
1. Each finding is also posted as a comment on its line, inviting 👍 (useful) or 👎 (not useful).
2. On the next run on that pull request, the action reads the reactions and turns them into dyetb marks (`.dyetb/marks.jsonl`, in the runner's checkout only), so a 👎 finding is hidden.

Rules:
- reactions from bot accounts are ignored;
- each mark is decided by the count of 👍 minus 👎, and a tie gives no mark;
- the record keeps the counts, never account names.

The new marks are also in the artifact (`marks-from-reactions.jsonl`). A team that wants them on other pull requests commits them. A finding's id includes its line number, so a mark stops applying when the line moves. This is dyetb's existing rule: a mark hides that exact finding.

**The repo's own CI coverage** is not used yet. `--coverage-data` exists on the command line. Reading it from CI is a possible later addition.

### Known limits

**Whole-suite maps on very large, fast-moving repos.** dyetb's cache holds a coverage map of every test file that reaches the code. On a very large suite whose shared files change often, that map costs more to build, store and keep valid than a pull request check can afford, and we are not working on it for now. What to expect:

- **The cache is large once unpacked.** On a public repo of 526 test files and 6,538 tests it is 237 MB unpacked, 1.8 MB compressed (zstd, as `actions/cache` packs it). The map is stored as text with every test's full name repeated for each line it runs, and nothing removes entries of earlier commits. Allow disk for the unpacked size, not the compressed one.
- **A check without a usable cache may give no verdict.** Measured on that public repo with `--no-cache` and a 12-minute budget on 2 CPUs (two real changes to a module that 526 test files import):
  - an 11-line change: 480 of 526 test files mapped in the mapping share (288 s), first verdict after 366 s, 1 of 1 break judged, 1 line not judged because the map was incomplete, exit `3` after 369 s;
  - a 60-line change to the same files: 506 of 526 test files mapped, then 6,300 tests to screen for flakiness; the budget ended in screening, no break was tried, exit `3`.

  Test files named after a changed module are mapped first (all 24 of them in the first 14 s of mapping here), but no break is judged until the mapping share has ended and the tests that run the changed lines are screened.
- **When shared files change often, the cache does not stay warm.** A change to a `conftest.py`, a pytest setting or a package `__init__.py` that imports its modules drops the entries below it, and the next runs pay for the map again. On that public repo, over 20 consecutive commits, 74% of the entries were still valid at the end, and 89% before one commit that changed a package `__init__.py` which registers its modules.

What works at that size: a scheduled, sharded warm-up on the default branch (above), `--map-share`, test roots or `--defer` to leave out the slowest files, and reading exit `3` as "not finished", never as a pass. When the disk, memory or time runs out, the run ends with a report (see [When disk, memory or time runs out](#when-disk-memory-or-time-runs-out)).

## What this implements and where it differs

dyetb implements practices described in published papers. It does not claim to be new. Every claim below is backed by a row in [`IMPLEMENTATION_NOTES.md`](../IMPLEMENTATION_NOTES.md) with the paper's section number.

**Sources:**
- **TSE:** Petrović, Ivanković, Fraser, Just. *Practical Mutation Testing at Scale: A view from Google.* arXiv 2102.11378.
- **SEIP:** Petrović, Ivanković. *State of Mutation Testing at Google.* ICSE-SEIP 2018.
- **ACH:** Foster et al. *Mutation-Guided LLM-based Test Generation at Meta.* arXiv 2501.12862.
- **H&C:** Harman, O'Hearn, Sengupta. *Harden and Catch for Just-in-Time Assured LLM-Based Software Testing.* arXiv 2504.16472.
- **VP:** Vera-Pérez, Danglot, Monperrus, Baudry. *A comprehensive study of pseudo-tested methods.* arXiv 1807.05030.

### What `dyetb check` takes from Google's papers

| What | Source | Notes row |
|---|---|---|
| Break only changed lines that at least one test runs | TSE §1, §2 intro, §2.1; SEIP §3 | G1, G2 |
| Run only the tests that run the line | TSE §2.1; SEIP §2.3.2 | G3 |
| At most one break per line; if it is caught, try no other | TSE §2.2, §4.1, §5.3; SEIP §3 | G4 |
| Shuffle the operators and use the first that applies | TSE §4.1; SEIP §3 | G5 |
| Five operators (arithmetic, logical, relational, unary insertion, statement removal), no absolute-value operator | TSE §2.2, Table 1; SEIP §3 | G7, G8 |
| Skip code not worth a test ("arid"), decided before any break is made; a block counts as arid when everything in it is | TSE §2.2, §3.1–§3.2, App. A; SEIP §4, App. A | G9–G16 |
| "Not useful" feedback from developers | TSE §2.4, §3.1, §5.1; SEIP §2.3.1, §4.1 | G17 |
| Show at most 7 × the number of changed files, chosen at random beyond that | TSE §2.3 | G18 |
| Show the same break on the same line every time | TSE §3.2.4 | G20 |

### Where dyetb differs from those papers

1. **Python, local, a single developer, and no history.** Google's filter rules were tuned on Google's code and on feedback from thousands of developers (TSE App. A). dyetb starts with a first set of rules adapted to Python. Google's own reported usefulness for Python was 70.6%, its lowest language (TSE §5.4).
2. **No learned operator order.** TSE §4.2–§4.5 orders operators by what survived in millions of past breaks. dyetb has no such history, so it uses the seeded shuffle that SEIP and TSE §4.1 describe.
3. **Feedback hides single findings; nothing generalises it automatically.** At Google, generalising feedback into rules was done by hand (TSE §3.1), and automatic inference was future work (SEIP §6). In dyetb a person adds the rule.
4. **Findings go to the terminal, JSON and an exit code, not into code review.** At Google, findings appear in code review and never block (TSE §2.4). Whether `dyetb check` blocks CI is your choice. SEIP §5.4 warns that a tool developers must run separately is used much less. dyetb is such a tool for now.
5. **Breaks are written into a private copy of the repo,** not into a temporary version-control state (TSE §2.3). The effect is the same.
6. **Some code is never broken:** `def`, `class` and `import` lines, default argument values, and module-level code such as tables and constants (anything that runs only when a module is imported). Google's rules skip default values (SEIP App. A.2.5). Skipping the rest is dyetb's own choice: such lines are not test goals for a single change. They are listed separately in the report. A line that some test runs is broken, and every test file whose import at collection runs that line judges it too.
7. **Flaky tests are set aside before anything is broken.** Every test that would judge a break is run three more times on the unchanged code, and a test that fails or changes result in any run never counts as noticing a break. The Google papers do not describe flaky-test handling (IMPLEMENTATION_NOTES G25).
8. **Speed:** breaks are run from a process that has already imported pytest and third-party libraries. The tests that run a line are tried fastest first, and `check` stops at the first one that notices. These choices are dyetb's own. `--all-tests` runs every test instead, and `--no-fork` starts a new process for every break. If a test that catches a break fails on unchanged code when started from that process but passes in a new one (a library whose background thread does not survive the fork, for example), dyetb stops using it for the rest of the check, judges the break again in new processes, and says so in the report.
9. **Which tests run a line is found from imports first, then from coverage.**
   - Google's papers compute line coverage for the change first and run the minimal set of tests it gives (TSE §2.1; SEIP §2.3.2, §3).
   - dyetb maps only the test files that import the changed code directly, then checks every negative verdict against a wider set (see `dyetb check` above).
   - The papers do not describe how Google chooses which tests to measure, so this selection and its wider check are dyetb's own.
10. **Python-specific readings of Google's rules are marked "dyetb" in `filter_rules.py`.** Two examples:
   - The logging rule reads "starts with log" as `log`, `log_*` or `logX`, so that `login()` is not skipped.
   - Raised `ValueError`s are *not* skipped, because Python projects often test them on purpose.

### What `dyetb keep` takes from Meta's papers

| What | Source | Notes row |
|---|---|---|
| Keep a test only if it builds, passes consistently, and catches a fault no existing test catches | ACH §1, Fig. 1; H&C §2.5 | M2, M3 |
| A test that fails on the current code may have found a real bug: a person decides | H&C §1, §3.3 | M13, M14 |
| Coverage is reported, never required | ACH §1, §6; H&C §2.5 | M6 |
| Show the breaks a kept test catches as examples | ACH §4.1–§4.2 | M7 |
| Model-written realistic faults; drop breaks identical once comments are removed; equivalence judged by a model, discarding only on a clear "yes" | ACH §2, §5.2–§5.3, Table 6 | M8, M9 |
| Existing tests and code must stay untouched for the guarantee to hold | H&C §2.2–§2.3 | M15 |

### Where `dyetb keep` differs from Meta's papers

1. **dyetb checks tests; it does not write them.** At Meta, a model writes the tests (ACH §2). With dyetb, an agent or a person writes them.
2. **Without a model, the breaks come from Google's operators,** not from a model. Meta does not describe a mode without a model.
3. **Model mode asks for one fault per function,** not Meta's whole-class rewrite with a fault in every method (ACH §2, Table 1). This way each break has one meaning.
4. **"Adds no new catching power" and "interferes" are dyetb's own reasons.** In Meta's design the targets are already only the breaks existing tests miss (ACH §1). The interference check (running the new test with the existing ones) is dyetb's reading of H&C §3's assumption that tests are independent.
5. **Meta stops after the first good mutant per class** (ACH §3, footnote 3). dyetb tries every break in the code the test runs, within the budget.
6. **The model mode has been tested only with a fake model** (`scripts/fake_model.py`), not a real one. The reference command for the Anthropic API has not been run.

### Choices the papers leave open (dyetb's own)

The papers do not say how to make these choices, so dyetb chose for itself:

1. **Caught** means a test that passed on the unchanged code fails, errors or times out with the break in place.
2. **Timeout** for a break is the larger of 5 s and 10 × the normal time of the tests being run.
3. **`dyetb keep`** requires a new test to pass 5 times on the real code. The Meta papers say only "consistently" (ACH §1).

## How it was checked

1. **Seeded fixture** (`tests/fixture`, checked by `tests/check_fixture.py`): every expected result matched, 30 of 30.
2. **Comparison with mutmut 3.9** (`tests/crosscheck_mutmut.py`): every mutmut 3.9 mutant on the fixture (62) and on the example app `examples/p4` (214) was also run through dyetb's runner. dyetb's runner and mutmut gave the same caught-or-survived verdict for all 276.
3. **Regression set** (`tests/regress.sh`, in Docker): the fixture, the comparison and the other cases in `tests/`. In the last full run before this preview, every case passed.

## Licence

Apache-2.0. Copyright 2026 Philip Mikal. See `../LICENSE` and `../NOTICE`; contributions per `../CONTRIBUTING.md`.
