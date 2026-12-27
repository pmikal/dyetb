#!/bin/sh
# dyetb regression set: check fixture, flaky case, widen case, progress case, p3 six times, mutmut cross-check,
# the monorepo case, the kept-logs/budget-cut/display-cap cases, the nothing-judged case, the order case,
# the warm case (fixture and example p4), the collection, config, agent, new-file, lazy-init, subprocess, subprocess-helper, collect-crash, subprocess-flaky, widen-flaky, norecurse, warm-progress, parallel, shard, estimate, defer, stop, cache-state, cache-compat, survival, collect-cache, warm-truth, uncertain, invalidation, parallel-screen, map-share, map-spent, save-early, phase-budget, reuse, dynamic-import, narrow-key, test-timeout, scoped, import-break, resource and fork cases, keep fixture, audit fixture, and the five example apps.
# Usage (from the repo root): tool/tests/regress.sh [OUT]   (default regress-out)
# DYETB_JOBS, when set, is passed to every run (mapping worker processes; compare_regress.py
# compares two outputs, e.g. DYETB_JOBS=1 against DYETB_JOBS=4).
set -u
OUT=${1:-regress-out}
rm -rf "$OUT"; mkdir -p "$OUT"; chmod 777 "$OUT"
docker build -q -t dyetb-tool:1 tool/tests >/dev/null
TOOL=${TOOL:-$PWD/tool}; T=$PWD/tool/tests
RUN0="docker run --rm --network none --cpus 2 --memory 4g -u 1000 -e DYETB_JOBS -v $TOOL:/opt/dyetb-tool:ro -v $T:/h:ro"
RUN="$RUN0 -v $PWD/$OUT:/out"
CK="python -m dyetb check --no-cache --quiet"
mkdir -p $OUT/fixture $OUT/flaky-case $OUT/widen-case $OUT/progress-case $OUT/p3-repeat $OUT/builds $OUT/keep-fixture
$RUN -v "$T/fixture":/fixture:ro dyetb-tool:1 sh -c "sh /h/fixture_repo.sh /tmp/fx >/dev/null && cd /tmp/fx &&
  $CK --json /out/fixture/report.json > /out/fixture/report.txt; python /h/check_fixture.py /out/fixture/report.json /fixture/dyetb-manifest.json > /out/fixture/check.md" || true
$RUN dyetb-tool:1 sh -c "cp -r /h/flaky_case /tmp/fc && cd /tmp/fc && rm -f /tmp/dyetb-flaky-case-* &&
  $CK --all --json /out/flaky-case/report.json > /out/flaky-case/report.txt; python /h/check_flaky_case.py /out/flaky-case/report.json /h/flaky_case/expected.json > /out/flaky-case/check.txt" || true
$RUN dyetb-tool:1 sh -c "sh /h/widen_case/make_repo.sh /tmp/wc && cd /tmp/wc &&
  $CK --base HEAD --json /out/widen-case/narrow.json > /out/widen-case/narrow.txt; $CK --base HEAD --full --json /out/widen-case/full.json > /out/widen-case/full.txt;
  python /h/check_widen_case.py /out/widen-case/narrow.json /out/widen-case/full.json /h/widen_case/expected.json > /out/widen-case/check.txt" || true
$RUN dyetb-tool:1 sh -c "cp -r /h/progress_case /tmp/pc && cd /tmp/pc && $CK --all --json /out/progress-case/report.json > /out/progress-case/report.txt;
  python /h/check_progress_case.py /out/progress-case/report.json /h/progress_case/expected.json > /out/progress-case/check.txt" || true
for i in 1 2 3 4 5 6; do
  $RUN -v "$PWD/examples/p3":/build:ro dyetb-tool:1 sh -c "mkdir -p /tmp/b && cp -r /build/. /tmp/b/ && find /tmp/b -name __pycache__ -prune -exec rm -rf {} + ; cd /tmp/b &&
    $CK --all --json /out/p3-repeat/run$i.json > /out/p3-repeat/run$i.txt" || true
done
$RUN -v "$T/fixture":/fixture:ro dyetb-tool:1 sh -c 'sh /h/fixture_repo.sh /tmp/fx >/dev/null && python /h/crosscheck_mutmut.py /tmp/fx /out/crosscheck-fixture \
    --source fixture_app --mutate fixture_app/quality.py --mutate fixture_app/core.py --tests tests/test_quality.py --tests tests/test_clean.py > /out/crosscheck-fixture.summary.json' || true
$RUN -v "$PWD/examples/p4":/build:ro dyetb-tool:1 sh -c 'mkdir -p /tmp/p4 && cp -r /build/csv_watcher/. /tmp/p4/ && find /tmp/p4 -name __pycache__ -prune -exec rm -rf {} + ;
    touch /tmp/p4/pyproject.toml && python /h/crosscheck_mutmut.py /tmp/p4 /out/crosscheck-p4 --source csv_watcher.py --mutate csv_watcher.py --tests tests > /out/crosscheck-p4.summary.json' || true
$RUN0 -v "$T/fixture":/fixture:ro -v "$PWD/$OUT/keep-fixture":/out dyetb-tool:1 sh -c 'sh /h/fixture_repo.sh /tmp/fx >/dev/null && python /h/check_keep_fixture.py /tmp/fx /out > /out/check.md' || true
for spec in "p1 todo_api" "p2 weather_cli" "p3 ." "p4 csv_watcher" "p5 reminder"; do
  set -- $spec; p=$1; sub=$2; mkdir -p $OUT/builds/$p
  $RUN -v "$PWD/examples/$p":/build:ro dyetb-tool:1 sh -c "mkdir -p /tmp/b && cp -r /build/$sub/. /tmp/b/ && find /tmp/b -name __pycache__ -prune -exec rm -rf {} + ; cd /tmp/b &&
    $CK --all --json /out/builds/$p/all.json > /out/builds/$p/all.txt" || true
done
mkdir -p $OUT/monorepo-case
$RUN dyetb-tool:1 sh /h/check_monorepo_case.sh /out/monorepo-case > $OUT/monorepo-case/check.txt 2>&1 || true
mkdir -p $OUT/logs-cut-cap
$RUN dyetb-tool:1 sh /h/check_logs_cut_cap.sh /out/logs-cut-cap > $OUT/logs-cut-cap/check.txt 2>&1 || true
mkdir -p $OUT/order-case
$RUN dyetb-tool:1 sh /h/check_order_case.sh /out/order-case > $OUT/order-case/check.txt 2>&1 || true
mkdir -p $OUT/nothing-case
$RUN dyetb-tool:1 sh /h/check_nothing_case.sh /out/nothing-case > $OUT/nothing-case/check.txt 2>&1 || true
mkdir -p $OUT/warm-case
$RUN -v "$T/fixture":/fixture:ro dyetb-tool:1 sh /h/check_warm_case.sh /out/warm-case > $OUT/warm-case/check.txt 2>&1 || true
mkdir -p $OUT/collection-case
$RUN dyetb-tool:1 sh /h/check_collection_case.sh /out/collection-case > $OUT/collection-case/check.txt 2>&1 || true
mkdir -p $OUT/config-case
$RUN dyetb-tool:1 sh /h/check_config_case.sh /out/config-case > $OUT/config-case/check.txt 2>&1 || true
mkdir -p $OUT/agent-case
$RUN -v "$PWD/examples":/e:ro -v "$PWD/action":/action:ro dyetb-tool:1 python /h/check_agent_case.py /out/agent-case > $OUT/agent-case/check.txt 2>&1 || true
mkdir -p $OUT/newfile-case
$RUN -v "$T/fixture":/fixture:ro dyetb-tool:1 sh /h/check_newfile_case.sh /out/newfile-case > $OUT/newfile-case/check.txt 2>&1 || true
mkdir -p $OUT/lazy-case
$RUN dyetb-tool:1 sh /h/check_lazy_case.sh /out/lazy-case > $OUT/lazy-case/check.txt 2>&1 || true
mkdir -p $OUT/subproc-case
$RUN dyetb-tool:1 sh /h/check_subproc_case.sh /out/subproc-case > $OUT/subproc-case/check.txt 2>&1 || true
mkdir -p $OUT/subproc-helper-case
$RUN dyetb-tool:1 sh /h/check_subproc_helper_case.sh /out/subproc-helper-case > $OUT/subproc-helper-case/check.txt 2>&1 || true
mkdir -p $OUT/collect-crash-case
$RUN dyetb-tool:1 sh /h/check_collect_crash_case.sh /out/collect-crash-case > $OUT/collect-crash-case/check.txt 2>&1 || true
mkdir -p $OUT/subproc-flaky-case
$RUN dyetb-tool:1 sh /h/check_subproc_flaky_case.sh /out/subproc-flaky-case > $OUT/subproc-flaky-case/check.txt 2>&1 || true
mkdir -p $OUT/widen-flaky-case
$RUN dyetb-tool:1 sh /h/check_widen_flaky_case.sh /out/widen-flaky-case > $OUT/widen-flaky-case/check.txt 2>&1 || true
mkdir -p $OUT/norecurse-case
$RUN dyetb-tool:1 sh /h/check_norecurse_case.sh /out/norecurse-case > $OUT/norecurse-case/check.txt 2>&1 || true
mkdir -p $OUT/warm-progress-case
$RUN -v "$PWD/action":/action:ro dyetb-tool:1 sh /h/check_warm_progress_case.sh /out/warm-progress-case > $OUT/warm-progress-case/check.txt 2>&1 || true
mkdir -p $OUT/parallel-case
$RUN dyetb-tool:1 sh /h/check_parallel_case.sh /out/parallel-case > $OUT/parallel-case/check.txt 2>&1 || true
mkdir -p $OUT/shard-case
$RUN dyetb-tool:1 sh /h/check_shard_case.sh /out/shard-case > $OUT/shard-case/check.txt 2>&1 || true
mkdir -p $OUT/estimate-case
$RUN dyetb-tool:1 sh /h/check_estimate_case.sh /out/estimate-case > $OUT/estimate-case/check.txt 2>&1 || true
mkdir -p $OUT/defer-case
$RUN dyetb-tool:1 sh /h/check_defer_case.sh /out/defer-case > $OUT/defer-case/check.txt 2>&1 || true
mkdir -p $OUT/stop-case
$RUN dyetb-tool:1 sh /h/check_stop_case.sh /out/stop-case > $OUT/stop-case/check.txt 2>&1 || true
mkdir -p $OUT/cache-state-case
$RUN -v "$PWD/action":/action:ro dyetb-tool:1 sh /h/check_cache_state_case.sh /out/cache-state-case > $OUT/cache-state-case/check.txt 2>&1 || true
mkdir -p $OUT/cache-compat-case
$RUN dyetb-tool:1 sh /h/check_cache_compat_case.sh /out/cache-compat-case > $OUT/cache-compat-case/check.txt 2>&1 || true
for c in survival collect_cache warm_truth uncertain invalidation parallel_screen map_share map_spent save_early phase_budget reuse dynamic_import narrow_key test_timeout scoped import_break; do
  mkdir -p $OUT/$c-case
  $RUN -v "$PWD/action":/action:ro dyetb-tool:1 sh /h/check_${c}_case.sh /out/$c-case > $OUT/$c-case/check.txt 2>&1 || true
done
mkdir -p $OUT/resource-case
$RUN0 -v $PWD/$OUT:/out --memory 400m --memory-swap 400m --tmpfs /small:size=24m,uid=1000 dyetb-tool:1 sh /h/check_resource_case.sh /out/resource-case > $OUT/resource-case/check.txt 2>&1 || true
mkdir -p $OUT/fork-case
$RUN dyetb-tool:1 sh /h/check_fork_case.sh /out/fork-case > $OUT/fork-case/check.txt 2>&1 || true
TOOL=$TOOL sh tool/tests/audit_fixture_env.sh "$OUT/audit-fixture" > "$OUT/audit-fixture.log" 2>&1 || true
echo "regression done: $OUT"
