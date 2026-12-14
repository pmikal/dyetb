#!/bin/sh
# Parallel mapping: one job and four jobs give the same map and the same verdicts.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH. Usage: check_parallel_case.sh OUTDIR
O="$1"; mkdir -p "$O"
sh /h/parallel_case/make_repo.sh /tmp/pcr >/dev/null && cd /tmp/pcr
for j in 1 4; do
  python -m dyetb warm --jobs $j --cache-dir /tmp/pc-cache$j --budget 5m --json "$O/warm$j.json" > "$O/warm$j.txt" 2> "$O/warm$j.err"; echo "$?" > "$O/warm$j.exit"
  python -m dyetb check --all --no-cache --jobs $j --budget 5m --json "$O/check$j.json" > "$O/check$j.txt" 2> "$O/check$j.err"; echo "$?" > "$O/check$j.exit"
done
python /h/compare_maps.py /tmp/pc-cache1 /tmp/pc-cache4 > "$O/compare_maps.txt" 2>&1
# four jobs cut short by the budget, then resumed: the same cache as one job in one go
python -m dyetb warm --jobs 4 --cache-dir /tmp/pc-cut --budget 6s --json "$O/cut1.json" > "$O/cut1.txt" 2> "$O/cut1.err"; echo "$?" > "$O/cut1.exit"
python -m dyetb warm --jobs 4 --cache-dir /tmp/pc-cut --budget 5m --json "$O/cut2.json" > "$O/cut2.txt" 2> "$O/cut2.err"; echo "$?" > "$O/cut2.exit"
python /h/compare_maps.py /tmp/pc-cache1 /tmp/pc-cut > "$O/compare_cut.txt" 2>&1
python /h/check_parallel_case.py "$O"
