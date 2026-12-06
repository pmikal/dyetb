# Changelog

## 0.1.0 (preview, not yet released)

First public preview.

- `dyetb check`: breaks the lines a commit changed, one break per line, and reports where no test noticed. The main command.
- `dyetb keep` (experimental): keeps a new test only if it catches a break that no existing test catches.
- `dyetb audit` (experimental): a findings-only report on the whole suite.
- `dyetb hook` (experimental) and `dyetb protect`: coding-agent integration.
- `dyetb warm`: fills the cache (coverage map and flaky-test screening) without breaking anything.
- `dyetb mark`: hides a finding that is not worth a test.
- GitHub Action (`action.yml`): runs `dyetb check` on pull requests and posts one comment. Report only. Optional warm-up workflow and reaction feedback.

Known limits are listed in the README.
