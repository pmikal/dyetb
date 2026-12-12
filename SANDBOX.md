# Isolated test execution

`dyetb auto-intent` runs each generated test in a disposable Docker container.
`dyetb replay --image IMAGE` uses the same boundary for historical mutation checks.
These commands need a **trusted, locally built Linux image** and a Docker engine
reachable over a local Unix socket. They never pull an image during a run. A
missing engine or image, a timeout, or an invalid report produces an error.
There is no automatic switch to host execution.

## Prepare a runner

From a trusted dyetb checkout, build with the `tool` directory as context.

```sh
docker build -f sandbox.Dockerfile -t dyetb-sandbox:local ./tool
DYETB_SANDBOX_IMAGE=dyetb-sandbox:local PYTHONPATH=tool python -m pytest -q tool/tests/test_sandbox.py
```

The example image contains Python 3.12, Git, dyetb, pytest and coverage. Docker
build needs access to its package sources. Use a reviewed base image and pinned
dependency versions for reproducible measurements. Rebuild whenever the
installed dyetb version changes. Use the same revision inside and outside the
container. A stale verifier can change which tests count as repairs.

For a project with other runtime or pytest dependencies, extend this image in
a trusted build from the project's dependency lock. Install dependencies before
running generated tests. Keep the project's source out of the image so imports
resolve to the snapshot. Do not copy tokens or package registry credentials into
any layer. Record the resulting image ID alongside the experiment and pass it
to `--image`. A project needing external services, writable system directories
or privileged tests may be inconclusive in this environment.

## Boundary and limits

- dyetb sends a temporary archive of the project and any draft overlays over
  standard input. No repository path, report directory or Docker socket is
  mounted in the container. Draft paths cannot replace archived files.
- Ordinary runs omit hidden files and directories except `.dyetb.toml`,
  `.gitignore` and `.coveragerc`. Common cache directories, secret filenames,
  key files, database files and virtual environments are also omitted. The
  runner refuses symlinks and special files. Missing fixtures and configuration
  can affect test results. Compare a known passing test with normal CI first.
- Only use a clean, credential-free checkout. **File filters cannot identify
  secrets embedded in source, fixture data or arbitrary files.** Replay also
  includes the synthetic Git metadata and tracked blobs of the historical
  revisions, even for paths filtered out of the working copy. A repository with
  sensitive history must remain in an approved environment.
- Runtime isolation uses a non-root identity, no network, no Linux capabilities,
  no privilege escalation, a read-only container filesystem and a writable
  1 GiB temporary filesystem. Limits are two CPUs, 2 GiB memory, 128 processes,
  100,000 input files, approximately 256 MiB of input and 16 MiB per JSON report.
  Timeout cleanup may take up to an additional five seconds.
- Generated code and the target project can influence the report. Treat all
  findings as evidence for review. Keep reports private. Containers share the
  host kernel and cannot provide absolute isolation. Use dedicated ephemeral
  runners for unfamiliar code.
- The model adapter and optional adjudicator are **trusted host commands**.
  Their input and network access require separate review. This Docker
  boundary covers generated pytest execution only. Ordinary `check`, `verify`,
  `intent` and explicitly trusted local replay execute on the caller's machine.
