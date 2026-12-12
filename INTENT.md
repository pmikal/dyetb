# Check an independent expectation

A test can catch a mutation and still protect the wrong behaviour. Start from the
original issue, acceptance criteria or public contract. Write the expectation
before looking at the proposed implementation where possible. Record any public
API details the test author needs in the spec.

## Run a reviewed test

Save this as `requirements.json` and supply the named pytest test separately.
Use an exact node ID relative to the project root, including the parameter ID
for a parametrized case.

```json
{
  "requirements": [
    {
      "id": "minimum",
      "expectation": "An order of exactly 100 qualifies for free shipping.",
      "test": "tests/test_shipping.py::test_minimum"
    }
  ]
}
```

```sh
dyetb intent requirements.json --path . --budget 2m --json intent-results.json
```

dyetb runs each node twice in fresh pytest processes in a temporary project copy.
The time budget covers the whole set. The report records the manifest SHA-256,
each trial and the verdict. A **candidate** means both runs failed an assertion at
the same line in the test file. Check the expectation, fixtures and failure against
the spec before calling it a bug. A passing test tells you only about that example.

| Exit | Meaning, in order of precedence |
| --- | --- |
| 3 | Budget exhausted |
| 2 | Invalid input, collection error, unexpected exception or other execution failure |
| 4 | Skipped, expected failure, unexpected pass or inconsistent trials |
| 1 | At least one candidate |
| 0 | All expectations passed twice |

## Optionally draft tests from a spec

Use a trusted local adapter if you want to generate proposals. The normal check,
observation and intent commands never invoke this adapter.

```sh
dyetb propose-intent issue.txt --out review-42 --budget 2m --command python /absolute/path/to/adapter.py
```

Put `--command` last. dyetb passes its remaining arguments directly to the
executable without a shell. It starts in an empty temporary directory and
receives only the UTF-8 spec on standard input. The adapter inherits your
environment and system access. It can still read files and contact external
services. Choose an adapter and isolation policy appropriate for your data.
dyetb supplies no hosted model, credentials or automatic upload.

The adapter should return one JSON object on standard output, up to 1 MiB.
Use a unique ID and one top-level pytest function with an assertion per
requirement. Keep generated tests unparametrized so each has a single node ID.

```json
{
  "requirements": [
    {
      "id": "minimum",
      "expectation": "An order of exactly 100 qualifies for free shipping.",
      "source": "from shipping import shipping_fee\n\ndef test_minimum():\n    assert shipping_fee(100) == 0\n"
    }
  ]
}
```

The output directory must be new. A successful proposal writes
`requirements.json` and inert `.py.txt` drafts with hashes of the spec and each
draft. Bad responses or adapter errors return 2. A timeout returns 3.
dyetb checks syntax and structure without importing or executing generated code.
These checks do **not** make generated code safe.

Read each draft and check the expectation against the original spec. Copy approved
drafts to the `.py` paths named before `::` in the manifest, taking care to avoid
overwriting existing files. Edit the manifest if you use different paths or reject
a proposal. Keep the original drafts for provenance. Their hashes identify the
original bytes and don't enforce the contents of reviewed files. Run
`dyetb intent review-42/requirements.json` only after review, in the same isolated
environment you use for project tests. Neither step changes the PR automatically.
