#!/bin/bash
# 起（或更新）存储 VM 和里面的文件服务。可重复跑。平台层平时会自己把它看住，这个脚本用于第一次装和改了代码之后。
#   storage/up.sh
set -euo pipefail
cd "$(dirname "$0")/.."
H=$HOME/.colima-hatch
[ -f "$H/default/colima.yaml" ] || { echo "$H 不在，不敢动 colima" >&2; exit 1; }
export COLIMA_HOME=$H
if [ ! -f "$H/fs/colima.yaml" ]; then   # 规格照计算那台（nbd 模块的装法也在里面），只把它改小
  mkdir -p "$H/fs"
  sed -E 's/^cpu: .*/cpu: 1/; s/^memory: .*/memory: 1/; s/^disk: .*/disk: 10/; s/^hostname: .*/hostname: hatch-fs/' \
    "$H/default/colima.yaml" > "$H/fs/colima.yaml"
fi
colima status fs >/dev/null 2>&1 || \
  DOCKER_CONFIG=$HOME/.hatch-platform/docker colima start fs   # colima 会改写 docker context，给它一份自己的
export DOCKER_HOST=unix://$H/fs/docker.sock
if ! docker image inspect hatchos/fileserver-livedisk-r2:1.0 >/dev/null 2>&1; then   # 底座从计算那台搬，不重新编译
  docker -H "unix://$H/default/docker.sock" save hatchos/fileserver-livedisk-r2:1.0 | docker load
fi
docker build -q -f services/fileserver/Dockerfile.storage -t hatchos/fileserver-storage:1.0 services/fileserver
if docker exec hatch-fileserver test -x /app/prod-inside.sh 2>/dev/null; then
  plan=$(docker compose --env-file .env -f storage/docker-compose.yml up -d --dry-run 2>&1)
  # 要换容器才卸盘；租约交还了，新的不用等 90 秒
  [[ $plan != *Recreate* ]] || docker exec hatch-fileserver /app/prod-inside.sh detach
fi
docker compose --env-file .env -f storage/docker-compose.yml up -d
for _ in $(seq 120); do
  code=$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://127.0.0.1:18083/list?path=" || true)
  [ "$code" = 403 ] && { echo "存储层就绪"; exit 0; }
  sleep 1
done
echo "文件服务没有就绪" >&2; docker logs --tail 20 hatch-fileserver >&2; exit 1
