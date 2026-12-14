#!/bin/sh
# Sharded against single warm-up on every fixture repo: for each, one warm-up (twice, to see whether
# the fixture is deterministic on its own), three shards merged and finished, then dyetb check --all
# with each cache (with the single one twice). check_shard_equal.py compares map digests, map entries and verdicts.
# Runs inside dyetb-tool:1 with the tool on PYTHONPATH, the examples at /e and the fixture at /fixture.
# Usage: check_shard_equal.sh OUTDIR
O="$1"; mkdir -p "$O"
build() {    # NAME: build the repo in /tmp/se/NAME/repo
  d=/tmp/se/$1/repo; mkdir -p /tmp/se/$1
  case $1 in
    fixture) sh /h/fixture_repo.sh $d >/dev/null 2>&1 ;;
    p1) cp -r /e/p1/todo_api $d ;; p2) cp -r /e/p2/weather_cli $d ;; p3) cp -r /e/p3/. $d ;;
    p4) cp -r /e/p4/csv_watcher $d && touch $d/pyproject.toml ;; p5) cp -r /e/p5/reminder $d ;;
    fork_case) cp -r /h/fork_case/repo $d ;; norecurse_case) cp -r /h/norecurse_case/default $d ;;
    *) if [ -f /h/$1/make_repo.sh ]; then sh /h/$1/make_repo.sh $d >/dev/null 2>&1; else cp -r /h/$1 $d; fi ;;
  esac
  find $d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null
}
W="python -m dyetb warm --jobs 1 --quiet --budget 10m"
for n in fixture p1 p2 p3 p4 p5 budget_case cap_case collect_crash_case config_case crash_case cut_case flaky_case \
         fork_case lazy_case monorepo_case norecurse_case nothing_case order_case parallel_case progress_case \
         shard_case subproc_case subproc_flaky_case subproc_helper_case warm_progress_case widen_case widen_flaky_case; do
  build $n; R=/tmp/se/$n; mkdir -p "$O/$n"; cd $R/repo || continue
  $W --cache-dir $R/ref --json "$O/$n/ref.json" > "$O/$n/ref.txt" 2>&1
  $W --cache-dir $R/ref2 --json "$O/$n/ref2.json" > /dev/null 2>&1
  for k in 1 2 3; do $W --shard $k/3 --cache-dir $R/s$k --json "$O/$n/shard$k.json" > "$O/$n/shard$k.txt" 2>&1; done
  python -m dyetb warm --merge $R/s1 $R/s2 $R/s3 --cache-dir $R/m > "$O/$n/merge.txt" 2>&1
  $W --cache-dir $R/m --json "$O/$n/final.json" > "$O/$n/final.txt" 2>&1
  python /h/compare_maps.py --effective $R/ref $R/m > "$O/$n/compare.txt" 2>&1
  python /h/compare_maps.py --effective $R/ref $R/ref2 > "$O/$n/compare_self.txt" 2>&1
  python -m dyetb check --all --jobs 1 --quiet --budget 5m --cache-dir $R/ref --json "$O/$n/check_ref.json" > /dev/null 2>&1
  python -m dyetb check --all --jobs 1 --quiet --budget 5m --cache-dir $R/m --json "$O/$n/check_merged.json" > /dev/null 2>&1
  python -m dyetb check --all --jobs 1 --quiet --budget 5m --cache-dir $R/ref --json "$O/$n/check_ref2.json" > /dev/null 2>&1
  echo "done $n"
done
python /h/check_shard_equal.py "$O"
