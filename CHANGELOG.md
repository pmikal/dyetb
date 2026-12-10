# Changelog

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
