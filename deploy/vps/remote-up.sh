#!/bin/bash
# 在 VPS 的部署目录里运行（.env 已就位）：构建、按依赖顺序拉起。可重复执行：
# 定义和镜像都没变的容器，compose 不会动它。
set -euo pipefail
cd "$(dirname "$0")/../.."
val() { sed -n "s/^$1='\(.*\)'\$/\1/p" .env; }
say() { echo "[up] $*"; }

say "构建镜像（没变的走缓存）"
docker compose build -q

if [[ ",$(val COMPOSE_PROFILES)," == *,offline-seed,* ]]; then
  say "自带 postgres"
  docker compose up -d --wait postgres
  say "建表（只执行没跑过的迁移）"
  docker compose run --rm --no-deps -T -v "$PWD/db:/db:ro" --entrypoint python3 sentinel /db/migrate.py
fi

say "文件服务"
docker compose up -d fileserver
tok=$(val HOME_API_TOKEN)
for i in $(seq 60); do
  curl -fsS -m 3 -H "X-Home-Token: $tok" "http://127.0.0.1:18083/list?path=" >/dev/null 2>&1 && break
  [ "$i" = 60 ] && { echo "fileserver 120 秒内没有就绪" >&2; docker logs --tail 30 hatch-fileserver >&2; exit 1; }
  sleep 2
done

say "其余服务"
docker compose up -d --scale sandbox=0
# 沙箱的家目录由编排层挂好（integrations/hatchos/vm_disk.py），挂好之前它起不来：这里只把容器建出来，第一条命令时再启动
docker compose create sandbox
docker image prune -f >/dev/null
