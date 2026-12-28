#!/bin/bash
# 只读快照：容器清单、端点健康、各卷与家目录的内容哈希。用法：snap.sh before|after
export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock
cd "$(dirname "$0")"; R=../../..; L=$1
docker ps -a --no-trunc --format '{{.Names}}|{{.ID}}|{{.Image}}|{{.Status}}' | sort > $L-containers.txt
docker ps -aq | xargs docker inspect -f '{{.Name}} image={{.Image}} created={{.Created}}' | sort >> $L-containers.txt
tok=$(sed -n 's/^HOME_API_TOKEN=//p' $R/.env | tr -d "\"'")
c() { printf '%-34s %s\n' "$1" "$(curl -s -m 20 -o /dev/null -w '%{http_code}' "${@:2}")"; }
{ c "18088 /health" localhost:18088/health
  c "18083 /list (带口令)" -H "X-Home-Token: $tok" "localhost:18083/list?path="
  c "18083 / (无口令应 403)" localhost:18083/
  c "18082 /health" localhost:18082/health
  c "18081 / (无口令应 403)" localhost:18081/
  for p in 2024 2124 2125 2126 2127; do c "$p /ok" localhost:$p/ok; done
  c "3080 /" localhost:3080/; } > $L-health.txt
m=(); for v in $(docker volume ls -q | grep -E '^(hatch-os-lab_|fork-)' | grep -v pg_data); do m+=(-v "$v:/v/$v:ro"); done
{ docker run --rm --network none "${m[@]}" alpine sh -c 'for d in /v/*; do cd $d; echo "${d#/v/} $(find . -type f | wc -l) files $(find . -type f -print0 | sort -z | xargs -0 -r sha256sum | sha256sum | cut -c1-32)"; done'
  docker exec hatch-fileserver sh -c 'cd /export/home; find . -type f ! -name .vm-alive -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-32; find . -type f ! -name .vm-alive | wc -l' | tr '\n' ' ' | sed 's/^/HOME(livedisk) /'; echo
} > $L-data.txt
cat $L-health.txt $L-data.txt
