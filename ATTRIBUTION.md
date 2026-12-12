# Trace candidate regressions

Run this in a full Git checkout at the repository root. Start with a read-only scan of committed history.

```sh
dyetb attribute . --since 90d --observations .dyetb/observations \
  --budget 10m --json .dyetb/attribution.json
```

Omit `--observations` if you only have Git history. Repeat it with another directory such as `.dyetb/replay` to compare retrospective results. Use one repository per analysis. Keep the output private. It contains commit hashes, event identifiers, findings and possibly pytest node IDs. This command never contacts GitHub, posts comments or edits feedback journals.

## How to read the report

1. dyetb scans first-parent history from HEAD. Commit subjects and bodies mentioning fixes, incidents or reverts provide candidate signals. The scan also includes explicitly supplied fixes in the selected window.
2. For each candidate, dyetb compares the fix with its first parent. It traces deleted and replaced nonblank, non-comment Python source lines with Git blame, using their original line number and filename. New code with no removed line can leave the origin unresolved.
3. Origin confidence is **low** for blame, **medium** for an explicit Git revert reference to an ancestor and **confirmed** only for an ancestor explicitly identified in a reviewed production event. Blame identifies the last edit. Formatting changes, refactors and file moves can all mislead it.
4. Private `report.json` files link via `locator.head_sha`. Squash commits ending in `(#123)` and merge subjects starting with `Merge pull request #123` can link by PR number. A PR link can include several revisions. Only surviving findings at the traced file and line count as overlap. Stale findings and moved lines can produce false matches or misses. A matching line alone cannot establish that the finding would have prevented the bug.
5. The totals separate observation overlap from [historical replay](REPLAY.md) using the replay metrics file beside the report. Keep each pair together. GitHub's default metrics-only upload cannot support this lookup. Enable [private detailed artifacts](OBSERVATION.md) only where their contents are appropriate. If no details match, the absence of a link gives no evidence about test quality.

`totals.analyzed` counts candidate fixes, including confirmed ones. `totals.confirmed_events` counts distinct supplied events in the selected history. A single fix can address several incidents. For a production metric, examine the confirmed event's origin, matched revision, time of observation and defect mechanism. An overlapping finding from a later replay is retrospective evidence only.

## Supply confirmed escapes

Pass `--events events.json` for an incident export reviewed by a maintainer. Use unique opaque IDs and full lowercase Git hashes. Replace both example hashes with real commits. The optional `introduced` hash identifies the originating change. Without it, the production incident is confirmed while the proposed cause remains uncertain.

```json
{
  "events": [
    {
      "id": "incident-42",
      "confirmed": true,
      "fix": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "introduced": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    }
  ]
}
```

Use the landed fix on the first-parent branch. The origin may come from a side branch if reachable from the fix's first parent. A supplied origin outside that ancestry is rejected. Events outside the selected history are counted separately.

## Check the corrective tests

For trusted history only, run the following in a disposable, offline environment with the required Python dependencies and no credentials. Historical pytest files, configuration, plugins and application code execute with the permissions of that environment. Temporary working copies provide no security boundary.

```sh
dyetb attribute . --since 7d --replay-tests --trust-history \
  --budget 30m --json .dyetb/corrective-tests.json
```

The optional replay copies changed pytest files from the fix onto its first parent and runs them twice on each snapshot. A `distinguished` result requires identical test identities, two passing runs on the fix and the same nonempty set of failing test calls twice on the parent. Crashes, fixture errors, skips and collection failures cannot earn that result. Inspect the failure manually. An application exception or changed API can also make a test fail. Deleted tests, new helper modules and fixture changes can prevent replay. The comparison covers the immediate pre-fix state, not the suspected origin or the deployed environment.

Exit 0 means the scan completed. Exit 2 indicates invalid input or an execution error. Exit 3 means the budget expired, the checkout was shallow, or one or more supplied events fell outside the scan. The JSON retains finished rows on budget expiry. Individual replay verdicts can be inconclusive even when the scan completes.
