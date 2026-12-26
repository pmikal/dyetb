# Shadow mode

Run the full suite as today, make the plan it *would* have used, and compare. Nothing is skipped, so a wrong plan costs nothing but the evidence.

```sh
dyetb select --base "$BASE" --env current --json plan.json || [ $? = 3 ]     # before the tests, with the shared index
dyetb record --out records -- pytest -q                                      # the full suite, as always
dyetb measure --plan plan.json --records records --json measure.json         # what the plan would have skipped and missed
```

Keep `plan.json`, `measure.json` and the record files of every run.

**1. Record only** (days). Put `dyetb record --` before the test command on the main branch and merge into a shared index. Compare the job's duration with and without it. `measure` shows
`recorder_share`, the time in the recorder's own hooks, which is a lower bound of its cost.

**2. Shadow** (until you have seen enough *failures*). Add the plan and the comparison to pull requests. Judge by the number of failing runs seen, not by the number of runs: a week without a failure says nothing about misses.
With no miss in N failing changes, the true rate can still be up to about 3/N (95% confidence): 60 failing changes support "below 5%".

**3. Look at every miss.** `plan.missed_failures` lists them. `known_unreliable: true` has given different outcomes on the same code before. For any other: run the test alone on that revision. If it passes, it failed because of another test (that one is in the plan). If it fails, it is a real miss: stop, and please report it with the smallest example you can make.

**4. Prioritise.** `dyetb record --plan plan.json --plan-order -- pytest -x` on a plan whose `skip` you emptied runs everything, likely failures first. This is safe at any time.

**5. Skip on pull requests, run everything on the main branch.** The full run on main refreshes the index and catches what a plan missed. Keep comparing: a failure on main in a test that the pull request skipped is a miss.

**6. Reuse** last, with signed records only.

Go back a step when a deterministic miss appears. Turning the plan off needs no migration: remove `--plan`.
