# Warm progress case

Eight test files, one slow test each (1.2 s), so a warm-up takes about 20 s.

`check_warm_progress_case.sh`:
1. `dyetb warm --budget 10s`: cut during the coverage map. It must print each phase with the elapsed time, the map in test files done of 8, and at the end what was finished, what remains, and a labelled estimate. Exit 3.
2. `dyetb cache-status`: the map count of run 1, screening not started, an age. Exit 3.
3. `dyetb warm --budget 5m`: says it resumes from a partial cache and how much was done, reports each screening run in tests done of 8, and finishes. Exit 0.
4. `dyetb cache-status`: 8 of 8 test files, 8 of 8 tests, complete. Exit 0.
5. The same cut and resume through the Action's warm mode (`action/run.sh`, when mounted at /action): kind `budget` then `warm`, the summary in the job log and on the job summary page, with the cache status.
