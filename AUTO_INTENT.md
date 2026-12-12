# Autonomous intent checks

`dyetb auto-intent` takes the original issue or acceptance criteria, requests executable examples from a trusted adapter, and runs each proposed test twice on the current code in a disposable local container. The optional adjudicator and mutation replay happen **after** generation. No generated test runs on the host. No source or tests are committed.

Use this in a separate observation job. Keep adapters, credentials, the Docker image and the dyetb installation under your control. Never run a model adapter supplied by the pull request. Consult the [sandbox limits](SANDBOX.md) before enabling this on a runner. Treat project code, generated tests and returned evidence as untrusted. Docker limits exposure but does not make a hostile runner trustworthy.

## Run

Build the image from the dyetb checkout. Install the project's pinned test dependencies in a derived image if necessary. The image must already exist locally.

```bash
docker build -f sandbox.Dockerfile -t dyetb-sandbox:local ./tool
```

From the project checkout, use an original issue, a pre-change revision and only the API files that the generator needs. Give the output a new private directory outside the source tree.

```bash
dyetb auto-intent /private/issue.txt --path . \
  --image dyetb-sandbox:local --out /private/results/pr-42 \
  --base origin/main --context docs/shipping.md \
  --attempts 2 --budget 5m --max-cost-usd 2 \
  --judge 'python /trusted/adjudicator.py' \
  --command python /trusted/generator.py
```

`--base` and repeated `--context` are optional. dyetb reads the specified Git blobs, never their working-tree replacements, and records the resolved revision and spec hash. Without these flags it sends only the supplied spec and protocol metadata. A PR body may already describe the implementation. Prefer an independent issue or contract where available. Never put secrets in the specification or context. Trusted adapters run on the host, in an empty working directory with inherited environment and system access. They may transmit inputs to their configured services. Keep credentials out of the project and limit adapter permissions.

The first valid response is final. `--attempts` retries structurally invalid proposals only, without feeding back the proposed implementation or rewriting tests that challenge it. Transport, usage and sandbox failures stop the run. `--budget` covers the entire job from input reading through generation, replay, adjudication and mutation trials. For a human review step use [propose-intent](INTENT.md) instead.

## Adapter protocol

Put `--command` last. Its remaining arguments are passed as an argument list. `--judge` takes a single shell-quoted argument list. Neither invocation uses a shell. Requests are UTF-8 JSON on stdin. Each response is a single JSON object on stdout, up to 1 MiB.

```json
{
  "schema_version": 1,
  "operation": "generate",
  "spec": "Orders of exactly 100 qualify for free shipping.",
  "context": {"docs/shipping.md": "shipping_fee(amount) returns a fee."},
  "attempt": 1,
  "remaining_usd": 2.0
}
```

```json
{
  "requirements": [
    {
      "id": "minimum",
      "expectation": "An order of exactly 100 ships for free.",
      "source": "from shipping import shipping_fee\n\ndef test_threshold():\n    assert shipping_fee(100) == 0\n"
    }
  ],
  "usage": {"cost_usd": 0.02, "input_tokens": 110, "output_tokens": 72}
}
```

If the issue lacks enough information to write a meaningful test, return an empty `requirements` array. dyetb records an abstention and exits 4 without attempting to run tests. Each proposal needs a unique ID and one unparametrized top-level pytest function containing an assertion. Generated tests get dyetb-selected filenames under `tests/` **inside the container**. No matching local file is overwritten. A repeatable failure at the same assertion site is a candidate. Errors, skips, timeouts and inconsistent outcomes get separate verdicts.

A configured adjudicator receives `operation: "adjudicate"`, the same spec, context, schema and remaining allowance, plus the expectation, proposed source and two assertion-site strings in `runs`. It returns a nonempty `reason`, a `decision` of `likely_defect`, `invalid_expectation` or `uncertain`, and optional usage. This is a second opinion on whether the failing expectation follows from the spec. It cannot confirm a production defect or remove a candidate.

Adapters must enforce the requested remaining dollar allowance before invoking a provider. `remaining_usd` is null when no cost ceiling was requested. With `--max-cost-usd`, missing cost reporting stops the job, and an overrun prevents further calls. dyetb cannot undo an adapter's spend. Unreported token and cost totals remain unknown.

## Mutation evidence and outputs

Supply `--tasks /private/tasks` from an existing `dyetb check --tasks` run on this revision to cross-check passing proposals. Each passing test is paired with the first five task IDs by default. Change the limit with `--max-tasks`. Each pair runs `dyetb verify` in its own sandbox. A verified pair demonstrates that the test detected that particular break. A miss does not establish that the test is useless. Stale tasks or failed verification infrastructure remain errors.

- `auto-intent.json`, `requirements.json` and `.py.txt` drafts contain private evidence. Keep these out of shared metrics.
- `intent-counts.json` contains schema version 1, run ID, counts, timing and adapter usage without source text, spec, file paths or explanations.
- Exit 0 means the supplied expectations passed. Exit 1 flags candidates, 2 signals an execution or input error, 3 signals an exhausted budget, and 4 indicates inconclusive checks. Inspect the counts even when the exit code indicates an incomplete run.

## Example with a local model

[The example adapter](examples/intent_adapter.py) sends requests to a chat-completions server on 127.0.0.1. Supply a model that supports JSON output and start its server separately. From the project checkout, with the [local sandbox image](SANDBOX.md) already built, run

```bash
export DYETB_MODEL=your-local-model DYETB_MODEL_PORT=8080
export DYETB_JUDGE_MODEL=your-second-model DYETB_JUDGE_PORT=8081
export DYETB_BASE=origin/main DYETB_CONTEXT=docs/shipping.md
bash /path/to/dyetb/examples/intent-local.sh /private/issue.txt /private/results/pr-42
```

Omit both context settings to use only the spec. The second model settings are optional. Without them the same model evaluates its own proposals, which weakens independence. Set `DYETB_TASKS` to the task directory to verify passing cases against mutations. The local adapter records token counts when supplied by the server and refuses monetary caps because it has no pricing information. Confirm the local model server's own data handling before supplying private information. The ordinary PR workflow never launches a model.
