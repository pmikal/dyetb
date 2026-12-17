# Roadmap

Later work, not scheduled. One line each; nothing here is promised.

- **End-to-end pinning.** Publish a transitively pinned Action, or a supported SHA-pinned workflow, so teams with pinning policies need not rebuild the Actions plumbing themselves.
- **Separate repository hosts.** Support an Action source on another GitHub host than the consuming repository (Enterprise Cloud with data residency): an explicit API host, the source fetched by full SHA without credentials, or a documented cross-host checkout with scoped credentials.
- **Reconciliation at volume.** A collector that inventories every run attempt, tells pending, cancelled, failed and absent apart, and emits merge-base and head identity for deduplication.
- **Coverage and cost metrics.** Stable counts of eligible sites before and after narrowing, tests set aside, unsupported source, runner p90 and billable compute time, with unknown values explicit when collection or a budget stops early.
- **Safe setup diagnostics.** The setup phase and exception class in the Actions summary, with a redacted dependency or collection failure reason; raw diagnostics stay behind the private details option.
- **Cross-Python dependency isolation.** Put only dyetb's own package on the tests' `PYTHONPATH`, not the whole site-packages it was installed into, so a root run by another interpreter cannot load this one's coverage; the workaround is documented (README, "Several Python versions").
- **Package integrity and token split.** A hash-pinned install example for the CLI and its build backend, and a supported split where a collector fetches Actions metadata with a read token and hands a validated snapshot to a token-free summarizer step.
- **Save command at intervals.** `--save-cmd CMD --save-every MIN` for self-hosted runners with their own storage: dyetb runs the command when the map ends, after each screening run and at each interval, so a job killed partway through a phase loses minutes.
