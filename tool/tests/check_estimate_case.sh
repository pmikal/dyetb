#!/bin/sh
# Warm-up estimate: after collection, a labelled cold estimate and the files expected to be slowest;
# once the first batches are mapped, a measured one. Uses the shard case's repo (ten test files of
# 1 to 10 tests of 0.1 s). Runs inside dyetb-tool:1. Usage: check_estimate_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/shard_case/make_repo.sh /tmp/ecr >/dev/null && cd /tmp/ecr
python -m dyetb warm --jobs 2 --cache-dir /tmp/ec1 --budget 5m --json "$O/cold.json" > "$O/cold.txt" 2> "$O/cold.err"; echo $? > "$O/cold.exit"
# a warm-up cut early, then one that starts from what it measured
python -m dyetb warm --jobs 1 --cache-dir /tmp/ec2 --budget 4s --json "$O/cut.json" > "$O/cut.txt" 2> "$O/cut.err"; echo $? > "$O/cut.exit"
python -m dyetb warm --jobs 1 --cache-dir /tmp/ec2 --budget 5m --json "$O/resumed.json" > "$O/resumed.txt" 2> "$O/resumed.err"; echo $? > "$O/resumed.exit"
python /h/check_estimate_case.py "$O"
