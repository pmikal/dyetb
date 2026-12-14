#!/bin/sh
# Sharded warm-up: three shards merged give the cache one warm-up gives.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_shard_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/shard_case/make_repo.sh /tmp/scr >/dev/null && cd /tmp/scr
W="python -m dyetb warm --jobs 1"
$W --cache-dir /tmp/ref --budget 5m --json "$O/ref.json" > "$O/ref.txt" 2> "$O/ref.err"; echo $? > "$O/ref.exit"
for k in 1 2 3; do
  $W --shard $k/3 --cache-dir /tmp/s$k --budget 5m --json "$O/shard$k.json" > "$O/shard$k.txt" 2> "$O/shard$k.err"; echo $? > "$O/shard$k.exit"
done
$W --shard 2/3 --cache-dir /tmp/s2again --budget 5m --json "$O/shard2again.json" > /dev/null 2>&1
$W --shard 1/3 --shard-seed 7 --cache-dir /tmp/seed7 --budget 5m --json "$O/seed7.json" > /dev/null 2>&1
python -m dyetb warm --merge /tmp/s1 /tmp/s2 /tmp/s3 --cache-dir /tmp/merged > "$O/merge.txt" 2>&1; echo $? > "$O/merge.exit"
$W --cache-dir /tmp/merged --budget 5m --json "$O/final.json" > "$O/final.txt" 2> "$O/final.err"; echo $? > "$O/final.exit"
python /h/compare_maps.py --effective /tmp/ref /tmp/merged > "$O/compare.txt" 2>&1
python -m dyetb check --all --jobs 1 --cache-dir /tmp/ref --budget 5m --json "$O/check_ref.json" > "$O/check_ref.txt" 2>&1
python -m dyetb check --all --jobs 1 --cache-dir /tmp/merged --budget 5m --json "$O/check_merged.json" > "$O/check_merged.txt" 2>&1
# shard 1 cut short: the last warm-up maps what it left
$W --shard 1/3 --cache-dir /tmp/s1cut --budget 2s --json "$O/shard1cut.json" > "$O/shard1cut.txt" 2>&1; echo $? > "$O/shard1cut.exit"
python -m dyetb warm --merge /tmp/s1cut /tmp/s2 /tmp/s3 --cache-dir /tmp/merged2 > "$O/merge2.txt" 2>&1
$W --cache-dir /tmp/merged2 --budget 5m --json "$O/final2.json" > "$O/final2.txt" 2> "$O/final2.err"; echo $? > "$O/final2.exit"
python /h/check_shard_case.py "$O"
