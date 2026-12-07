#!/bin/sh
# dyetb audit on the fixture in the same environment as the isolation instrument fixture check:
# an internal Docker network with the dyetb-peer container, and the fixture's local services started
# in the test container. Usage (from the repo root): tool/tests/audit_fixture_env.sh OUT_DIR
set -eu
OUT=$1; mkdir -p "$OUT"; chmod 777 "$OUT"
NET=dyetb-audit-net; IMAGE=dyetb-isolation-check:1
docker build -q -t "$IMAGE" tool/tests/peer >/dev/null
docker rm -f dyetb-peer >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true
docker network create --internal "$NET" >/dev/null
cleanup() { docker rm -f dyetb-peer >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker run -d --rm --name dyetb-peer --network "$NET" -v "$PWD/tool/tests/fixture:/fixture:ro" "$IMAGE" python /fixture/services.py peer >/dev/null
docker run --rm --network "$NET" --cpus 2 --memory 4g -v "${TOOL:-$PWD/tool}:/opt/dyetb-tool:ro" \
  -v "$PWD/tool/tests:/h:ro" -v "$PWD/tool/tests/fixture:/fixture:ro" -v "$PWD/$OUT:/out" dyetb-tool:1 sh -c '
  sh /h/fixture_repo.sh /tmp/fx >/dev/null && chown -R 1000:1000 /tmp/fx &&
  (setpriv --reuid=1000 --regid=1000 --clear-groups python /tmp/fx/services.py local &) &&
  (python /tmp/fx/services.py local-root &) &&
  python - <<PY
import socket, time, os
for h, p in [("127.0.0.1", 18080), ("127.0.0.1", 5432), ("127.0.0.1", 18090), ("dyetb-peer", 8000), ("dyetb-peer", 19000)]:
    end = time.time() + 20
    while time.time() < end:
        try:
            socket.create_connection((h, p), 1).close(); break
        except OSError:
            time.sleep(0.2)
end = time.time() + 20
while not os.path.exists("/tmp/dyetb-fixture-other.sock") and time.time() < end:
    time.sleep(0.1)
print("services up")
PY
  cd /tmp/fx && setpriv --reuid=1000 --regid=1000 --clear-groups env HOME=/home/tester python -m dyetb audit --json /out/report.json > /out/report.txt;
  python /h/check_audit_fixture.py /out/report.json /out/report.txt /fixture/manifest.json > /out/check.md'
tail -1 "$OUT/check.md"
