# Sharded warm-up case

Ten test files of uneven size (file K holds K tests), 55 tests. `check_shard_case.sh`:

1. one warm-up of everything (the reference);
2. `dyetb warm --shard K/3` for K = 1, 2, 3, each into its own empty cache, and shard 2 again (same split);
3. `dyetb warm --merge` of the three caches, then one `dyetb warm` without `--shard`, which must map
   nothing and be complete, with the reference's map digest;
4. `dyetb check --all` with the reference cache and with the merged cache: same verdicts;
5. shard 1 cut by a tiny budget, merged with shards 2 and 3: the last warm-up maps what shard 1
   left and gives the same digest.

The split must cover every test file once and be balanced by test count.
