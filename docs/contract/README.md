# Test intelligence: integration contract 1.0

Ordinary test runs record what each test depended on. The records are merged into one index file. The index then answers
three questions about a revision: which tests must run, in what order, and which earlier passes still stand.
There is no server, account or separate mapping job: the interface is a command line, JSON and files you store where you like.

**Status: 1.0, experimental.** Use it in [shadow mode](SHADOW.md) first. How it works and where it can be wrong: [ARCHITECTURE.md](ARCHITECTURE.md).

```
dyetb record -- pytest -q                      # your command, plus record files in .dyetb/records/<run id>/
dyetb merge .dyetb/records                     # add them to .dyetb/index.sqlite
dyetb select --base origin/main --json plan.json
dyetb record --plan plan.json -- pytest -q     # leaves out what the plan rules out, records the rest
dyetb measure --plan plan.json --records full-run/ --json
```

Needs pytest 7.4 or later. Recording needs Python 3.12 or later for its normal speed; on 3.10 and 3.11 it uses `sys.settrace`, which is
slow and is given up when another tracer (coverage) is active. Such tests are then reported as unknown and run.

## The one rule for consumers

**Run everything that is not in `skip`.** Never build the list of tests to run from the plan: a new test, a renamed one
or one that was never recorded is not named in any plan. `dyetb record --plan` and `PYTEST_PLUGINS=dyetb.ti.apply` follow this rule.
If a plan is missing, unreadable, of an unknown contract major version, or made for another tree, run everything.

## Commands

All take `--path DIR` (repository root, default `.`) and `--json [FILE]` (no FILE: standard output).

### `dyetb record [--out DIR] [--run-id ID] [--shard LABEL] [--gzip] [--plan FILE [--plan-order]] [--no-record] -- COMMAND`

Runs COMMAND with the recorder loaded through `PYTEST_PLUGINS`, so it reaches pytest under make, tox, nox and pytest-xdist. Writes one
file per pytest process (`--gzip`: compressed). It changes no outcome, and **its exit code is COMMAND's own**. An error inside the recorder ends the
recording, never a test. `--no-record` with `--plan` only applies the plan.

### `dyetb merge RECORDS... [--index FILE] [--max-age-days N]`

RECORDS are files or folders (searched recursively for `*.jsonl`, `*.jsonl.gz`, `*.jsonl.part`). Any order, any number of times: a file that
is already in the index is a `duplicate`. Files of interrupted runs are merged as `incomplete` and never justify a skip.
One process may write an index at a time.

### `dyetb select [--base REV] [--head REV] [--index FILE] [--env latest|current|ID] [--model names|module] [--group test|file]`

Which recorded tests can the tree at `head` (default: the working tree) not affect? `base` only marks *candidates* and improves the
order; safety never rests on it. Every test gets one verdict:

| verdict | meaning | in the plan |
|---|---|---|
| unaffected | everything it was recorded to depend on is identical at `head`, and it passed on that | `skip` |
| affected | a named dependency differs | `run.tests`, with `reasons` |
| unknown | the evidence is missing, incomplete, from another environment, or the test is unreliable | `run.tests`, with a `code` |

Three things that are easy to mix up are separate fields: *conservative selection* is `skip`; *candidates* (`candidate: true`) are tests
whose recorded code holds a function the change touches; *priority* is the order of `run.tests`. That a test is no candidate is not
evidence that it is independent: only `skip` says that.

`--env current` compares with this interpreter's installed packages; a changed lock file or dependency list alone then changes nothing.
Use it when `select` runs in the environment the tests will run in. `latest` (default) takes the newest environment in the index.
`--model module` treats any change to a module's import-time code as affecting all that import it. `--group file` skips whole files only.

### `dyetb reuse [same options] [--accept-unsigned]`

Which earlier *passes* can stand in for a run on this tree? Selection says "this change cannot affect the test"; reuse asserts a result, so it asks for more:
outcome `passed`, the same environment (interpreter, packages, locale settings, declared variables, pytest options), a record with a valid
signature, a clean recorded tree, and no input the recorder cannot vouch for (clock, random values, network, databases, files outside the repository,
file-existence checks, subprocesses, undeclared environment variables). Everything else is listed under `run.tests` with its reason. Defaults: `--env current`, `--model module`, `--group file`.

### `dyetb measure [--index FILE] [--plan FILE --records FULL_RUN...]`

Size and cost of the index; with a plan and the records of a full run on the same tree, what the plan would have skipped and which failures it would
have missed. `missed_deterministic_failures` is the number to watch: failures of skipped tests that are not known to be unreliable.

`dyetb record` also keeps what it reads from the source files in `.dyetb/cache/` (by content, per Python version). It is only a speed-up: it may be deleted, and one written by another version of dyetb is not used. Anyone who can write it can change what is recorded, so treat it like the index: written on the main branch only.

### `dyetb check --index FILE`, `dyetb report`

`dyetb check` tries recorded tests of the changed functions first when an index is there (`--index`, default `.dyetb/index.sqlite`; `--no-index` turns it off). An old index is fine: it decides what is tried first, and a detection is confirmed as always. In `check --json`, `index.mode` is `none`, `partial` or `current`, and every entry of `verdicts` has a `class`:

| class | meaning |
|---|---|
| `detected_by_existing`, `detected_by_proposed` | a test of the suite, or the proposed one, fails reliably with the break in place |
| `survived_subset` | the tests that were run did not notice; says nothing of the others |
| `survived_complete` | every test the recorded dependencies cannot rule out was run (needs a current index) |
| `uncovered` | no test runs the line |
| `inconclusive` | budget or error; `why` says which |
| `flaky_or_invalid` | the judging test is unreliable |

Only `survived_complete` says that all tests that could not be ruled out were run, and only under the recorded dependency model. No survivor class proves that no test detects the fault.

Each such check stores which tests detected which breaks (`breaks-*.jsonl`, merged like records). `dyetb report --json` shows tests that detected nothing so far, overlapping and unreliable tests, and weakly protected functions, each with its amount of evidence. That is evidence, not proof; nothing is ever removed.

## Exit codes

| command | 0 | 2 | 3 | other |
|---|---|---|---|---|
| record | COMMAND's own code is returned | no COMMAND given (or COMMAND's own 2) | | 127: COMMAND could not be started |
| merge | merged; read `counts` for unreadable files | no record files, or the index cannot be written | | |
| select, reuse | a plan was made | wrong usage | **fallback: run everything.** The JSON is still written, with `fallback.code` and an empty `skip` | |
| measure | done | no index, or unreadable input | | |

In a shell with `set -e`: `dyetb select --json plan.json || [ $? = 3 ]`.

## Codes

`run.tests[].code`: `dependency-changed`, `configuration-changed`, `unseen-input` (starts a process, reads git data), `unreliable`,
`last-outcome-failed` (also `-error`, `-timed-out`, `-unknown`), `other-environment`, `incomplete-record`, `recorded-tree-unknown` (the recorded revision is not in this clone: fetch full history), `file-not-whole`; from reuse also `input-outside-model`,
`undeclared-environment`, `not-a-pass`, `unsigned-record`, `dirty-tree`, `packages-unknown`.
`fallback.code`: `no-usable-index`, `empty-index`. Treat a code you do not know as "run it".

## JSON

Schemas: [record](schemas/record.schema.json) (one line of a record file), [plan](schemas/plan.schema.json) (select and reuse), [merge](schemas/merge.schema.json),
[measure](schemas/measure.schema.json). Real outputs of a small example to develop against: [fixtures/](fixtures/). The tool's tests check its live output against these schemas.

Test ids are pytest node ids relative to `--path`, whatever pytest's rootdir is.

## Versions

`contract` is `MAJOR.MINOR`. Minor versions add fields, codes and commands: ignore what you do not know. A major version may remove or change meaning: refuse it and run everything.
Record files carry their own `format`; a newer dyetb reads all older formats of the same major contract. The **index is a cache**: its
layout is not part of the contract. When its version is not readable, `select` exits 3; merge into a new file, from kept records or from the next full run.

## Provenance and trust

Each record names its revision, tree, dirty state, run id, shard, environment and pytest options. The index keeps the run each verdict rests on (`recorded`).

With `DYETB_KEY` set, `record` writes `FILE.sig` (HMAC-SHA256 over the SHA-256 of the uncompressed file) and `merge` checks it. `reuse` accepts signed records only.
Whoever holds the key can assert that a test passed. So give it to runs of trusted code only, and not to runs of pull requests from forks: a pull request's
code runs in the same process as the recorder and could write what it likes. For the same reason, let only trusted branches write the shared index.
Records and the index hold paths, function names, test ids and the *names* of environment variables; no source text, and no values of variables or of a project's own pytest options (a short digest instead). Declare variables
that are part of the environment in `[tool.dyetb] reuse_env = ["NAME"]` or `DYETB_REUSE_ENV=NAME,...`; only a keyed digest of the value is stored, and only with a key.

## Storage

You choose where files live; dyetb reads and writes paths.

| artifact | written by | lifetime |
|---|---|---|
| `*.jsonl` + `.sig` | each pytest process | immutable; keep some days for audits and rebuilding |
| `index.sqlite` | one merge job on a trusted branch | replaceable at any time; publish by atomic rename or as a new object |
| `plan.json` | the plan job | the run |

Record files compress about 7 to 8 times with gzip and are read compressed. The index keeps the three newest distinct observations of each test per environment, so branches do not evict each other at once.

## Workflows

- [One job](workflows/simple.yml): record on every push, select on pull requests.
- [20 shards](workflows/sharded.yml): plan once, record in every shard, merge once.
- [Shadow mode](SHADOW.md): run everything and count what a plan would have missed. Start here.
