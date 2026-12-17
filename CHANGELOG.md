# Changelog

## Unreleased

- Fix: a pytest run stopped at its time limit while writing its results no longer ends the run with an internal error (`JSONDecodeError`). The results file is written under another name and renamed, and an unreadable one counts as a run without results (`tool/tests/test_results_file.py`).
- Mapping budget fix: the share counts time spent mapping, the narrow and wider maps together, not a point in time 40% into the budget. Before, a check whose screening and breaking ran past that point gave the wider map no time: changed test files stayed unmapped, lines were not judged and findings were "not certain" with budget left. Labels and the text now say when the mapping share, not the budget, ended a map (`widening.stopped_by`; `budget.map_spent_s` and `map_allowance_s` in the JSON; fixture `tool/tests/check_map_spent_case.sh`).
- Mapping budget: a check spends at most `--map-share` of its budget on the coverage map (default 40%; action input `map-share`), then judges with the map it has. In changed files an unmapped test file imports, lines no mapped test ran are "not judged: map incomplete" (`map_incomplete` and `not_judged_map` in the JSON); breaks mapped tests ran and did not notice stay findings labelled "not certain". A map cut short now keeps every batch that finished, not only those before the first unfinished one. On the fixture, a 60 s check maps for 23 s and judges, where before it mapped for 58 s and judged nothing (fixture `tool/tests/check_map_share_case.sh`).
- Not certain findings: each names how many test files that import its file were not mapped (`unmapped_test_files`), and is marked `certain: false`. The report, its JSON (`findings_count`) and `dyetb summary` (`findings_certain`, `findings_not_certain`) count certain and not certain findings apart.
- Parallel screening: with more than one worker (`--jobs`), the three flaky-test screening runs run at once, each in its own copy of the repo and each still one pytest process, so the same tests are set aside. On the fixture, screening took 21 s instead of 62 s (fixture `tool/tests/check_parallel_screen_case.sh`).
- Invalidation reasons: when stored map entries are no longer valid, `dyetb warm` and `dyetb check` say how many of those looked up, the share still valid, and the ten files whose change invalidated the most entries, with counts (`cache_invalidated` in the JSON; fixture `tool/tests/check_invalidation_case.sh`).
- Cache survival: a map entry depends only on the files its tests ran, the modules its test file imports, and the package `__init__.py` files on the way. It no longer depends on folder file lists, so a file added to a shared folder keeps every entry (cache format 6). On a public repo over 20 consecutive commits, the share of entries still valid went from 69% to 74%, and from 79% to 89% before the last commit, which changed a package `__init__.py` that registers its modules (fixture `tool/tests/check_survival_case.sh`).
- Test selection: the import graph and the collection are cached per file. A new commit parses and collects only the new and changed files (fixture `tool/tests/check_collect_cache_case.sh`).
- `dyetb warm` and `dyetb cache-status` give one count of mapped test files. A warm-up whose map has test files without an entry no longer says it is complete, and names them with the reason (fixture `tool/tests/check_warm_truth_case.sh`).
- A finding checked against part of the map says "Not certain" with the percent of the map, in the text, the JSON (`map_percent`) and the Action's comment (fixture `tool/tests/check_uncertain_case.sh`).
- Docs: what belongs in the cache key and what discards a cache or an entry, and how to keep several Python versions apart (each interpreter with its own coverage install). Later work is listed in `docs/ROADMAP.md`.
- Cache compatibility: a new dyetb version or commit reuses an existing cache unless the cache format changed. The cache keys (and the Action's cache key) no longer hold dyetb's version, and existing caches keep their keys. Each run says at start-up whether the cache was reused, empty or discarded, and why, naming the format, Python or packages that changed; `cache-info.json` records them (fixture `tool/tests/check_cache_compat_case.sh`).
- Every `dyetb check` result states the cache state: complete, partial with percent, cold, off or not needed (`Cache: ...` line, `cache_state` in the JSON, the Action's comment and shadow records). With a cold or partial cache and nothing judged, the first line says so (fixture `tool/tests/check_cache_state_case.sh`).
- `--stop-before` (Action input `stop-before`): dyetb stops its work this long before the budget ends, so the cache save after it always has time; `dyetb warm` keeps 10% of its budget by default and says so when it stops. A warm-up that ends on its budget keeps its progress (fixture `tool/tests/check_stop_case.sh`).
- `dyetb warm`: the time and slowest files of each finished map batch in the progress, and the mapping time of every test file in `<cache>/warm/mapping-times.json` and `.txt` (`--times-report PATH` for a copy; in the Action's artifact). `--defer PATTERN` and `--defer-slowest N` leave test files to a later warm-up; they are listed, the cache remembers them until a warm-up maps them, and until then checks do not run them and report lines only they may reach as not judged (fixture `tool/tests/defer_case`).
- `dyetb warm` prints a labelled estimate of a cold warm-up right after collection (a range from counts, or from times measured on earlier warm-ups) and the files expected to be slowest, then a measured estimate once the first batches are mapped (fixture `tool/tests/check_estimate_case.sh`).
- Sharded warm-up: `dyetb warm --shard K/N` maps one of N parts of the test files, split by the collected tests and `--shard-seed` and balanced by test count; `dyetb warm --merge DIR...` combines the shard caches, and a last `dyetb warm` maps what no shard finished. A matrix-job example is in the README (fixtures `tool/tests/shard_case` and `check_shard_equal.sh`).
- Cross-commit cache: the lines a source file runs outside any test are kept as the union over every pytest run of the map, as the map built in memory has them, no longer only the last batch's.
- Parallel mapping: the coverage map runs its batches in worker processes at once, by default one per CPU (`--jobs N`, `DYETB_JOBS`, Action input `jobs`), each in its own copy of the repo. A batch holds at most 20 test files. The map is the same as with one worker; the report's `map.digest` compares maps (fixture `tool/tests/parallel_case`).
- `dyetb warm` reports its progress: each phase as it starts and ends with the elapsed time, the coverage map in test files done of the total, and each screening run in tests done of the total. When the budget ends first, it says what was finished, what remains and an estimate of the time still needed. A warm-up resumed from a partial cache says how much was already done. Screening now keeps each finished run, so a cut warm-up continues from the next run.
- `dyetb cache-status`: how complete the warm cache is for the current commit (map and screening, counts and percent) and its age.
- Action, warm mode: progress in the job log, and the summary with the cache status on the job summary page. A warm-up cut by the budget is reported as `budget`, no longer as a failure. The warm-up workflow example takes a manual run with a long budget for the first install.
- `dyetb check`: a test file left out by pytest's own default norecursedirs (for example `build/`) is reported as "pytest's default (norecursedirs)", and as the repo's pytest configuration only when the repo set it. Report text only (fixture `tool/tests/norecurse_case`).
- `dyetb check`: in the wider check, a survivor whose new catch does not repeat is "unstable", never "no test noticed", the same rule as for every other judge (fixture `tool/tests/widen_flaky_case`).
- Trace candidate fixes and replay historical changes with `attribute`, `replay` and `compare`. Combine aggregate counts with `digest`.
- Check test effectiveness with `suite`, `matrix` and `refactor`. No tests are removed.
- Generate and replay independent expectations through a trusted adapter and a disposable Docker runner with `auto-intent`.
- Cache format 5 invalidates earlier coverage and screening caches. Shadow mode uses automatic fork fallback by default.

- Measure every PR by default, restore warm caches in shadow mode and reconcile missing head revisions against GitHub. Include setup time, mutation failure type, PR denominators and latency percentiles in daily reporting.
- Draft independent tests using an optional external command with `propose-intent`.
- Require a repeatable failing test during verification. Crashes, timeouts, skips and collection failures no longer verify a repair.

- Observe PRs with deterministic sampling, versioned metrics and an optional detailed report. GitHub Action mode `shadow` runs without PR comments.
- Replay independent requirements with `intent`. Review daily observations with `summary`, `feedback` and `outcome`.
- Report internal pytest collection failures as execution errors. Add a schema version to check and verification JSON and elapsed verification time.

- `dyetb check`: a survivor is also run against every other test that runs its function, so a lazy one-time initialisation credited by the coverage map to its first caller alone is no longer reported as "no test noticed" (fixture `tool/tests/lazy_case`).
- `dyetb check`: a survivor is also run against the tests that run the code in a child Python process (they start `subprocess`/`os.system` or use `sys.executable`), which the coverage map cannot credit; such a test now notices a break it catches (fixture `tool/tests/subproc_case`).
- `dyetb check`: a test also counts as running the code in a child process when it does so through a helper function or method in the same file (fixture `tool/tests/subproc_helper_case`).
- `dyetb check`: a pytest crash while collecting the tests (internal error, or pytest dies) stops the check with exit 2, "could not run", and the error; before, the check went on and the test files lost in the crash were described as left out by the repo's configuration (fixture `tool/tests/collect_crash_case`).
- `dyetb check`: the tests added to a survivor by the two steps above (other tests that run its function, and child-process tests) follow the same flaky rules as every judge: a catch that does not repeat makes the break "only in some runs", where it was "no test noticed" before; a catch whose test then fails on unchanged code sets that test aside, as before (fixture `tool/tests/subproc_flaky_case`).
- `dyetb check`: a catching test that fails its re-run on unchanged code only when started from the fork server (it passes in a new Python process) no longer has the test set aside; the fork server is stopped for the rest of the check and the break judged again in new processes, so such suites no longer get false "no test noticed" (fixture `tool/tests/fork_case`).

## 0.1.0 (preview, not yet released)

First public preview.

- `dyetb check`: breaks the lines a commit changed, one break per line, and reports where no test noticed. The main command.
  - Monorepos: each subproject is collected and run in a pytest process of its own.
  - A test file that imports the changed code but is not collected is named, with the reason. If it failed to collect, the lines it may reach are "not judged", never "no test noticed".
  - Optional configuration (`[tool.dyetb]` or `.dyetb.toml`): test roots, the pytest command and the folder pytest starts in per root, and source paths. With none, the report says in one line what was detected.
- Agent mode: `dyetb check --tasks DIR` writes one task per finding (the break as a diff, the tests that ran the line and passed, the goal, the verify command); `dyetb verify ID TEST_FILE` checks that a new test passes on the current code and fails with the break, twice each, in a private copy; `dyetb verify --all DIR` summarises. Each task also says what to do when no test can tell the two versions apart: `dyetb mark ID not-useful --reason "..."`, no test; `verify --all` counts marked tasks separately. No model calls. The Action's comment shows each task, collapsed.
- `dyetb keep` (experimental): keeps a new test only if it catches a break that no existing test catches.
- `dyetb audit` (experimental): a findings-only report on the whole suite.
- `dyetb hook` (experimental) and `dyetb protect`: coding-agent integration.
- `dyetb warm`: fills the cache (coverage map and flaky-test screening) without breaking anything.
- `dyetb mark`: hides a finding that is not worth a test.
- GitHub Action (`action.yml`): runs `dyetb check` on pull requests and posts one comment. Report only. Optional warm-up workflow and reaction feedback.

Known limits are listed in the README.
