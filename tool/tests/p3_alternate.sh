#!/bin/sh
# p3 run N times on two tools, alternating (D-072 item 7 method). Usage: p3_alternate.sh OUT N TOOL_A TOOL_B
O="$1"; N="$2"; A="$3"; B="$4"; mkdir -p "$O"; chmod 777 "$O"
i=1; while [ $i -le $N ]; do for v in a b; do [ $v = a ] && TL=$A || TL=$B
  docker run --rm --network none --cpus 2 --memory 4g -u 1000 -v $TL:/opt/dyetb-tool:ro -v $PWD/examples/p3:/build:ro -v $PWD/$O:/out dyetb-tool:1 \
    sh -c "mkdir -p /tmp/b && cp -r /build/. /tmp/b/ && cd /tmp/b && python -m dyetb check --no-cache --quiet --all --json /out/$v-$i.json > /out/$v-$i.txt"
done; i=$((i+1)); done
