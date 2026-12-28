#!/bin/bash
# 在 VPS 的部署目录里运行（.env 已就位）：构建、按依赖顺序拉起。可重复执行：
# 定义和镜像都没变的容器，compose 不会动它。
set -euo pipefail
cd "$(dirname "$0")/../.."
val() { sed -n "s/^$1='\(.*\)'\$/\1/p" .env; }
HB=$(val HOME_BACKEND); say() { echo "[up] $*"; }

say "构建镜像（没变的走缓存）"
if [ "$HB" = livedisk ]; then
  docker build -q -t hatchos/livedisk:v1 livedisk/v1 >/dev/null
  docker build -q -f livedisk/v1/fileserver/Dockerfile -t hatchos/fileserver-livedisk:1.0 . >/dev/null
fi
docker compose build -q

if [ "$HB" = livedisk ] && [ "${LIVEDISK_CREATE:-}" = 1 ]; then
  # init 是 create-only：卷已存在就在这一步失败退出，在跑的 fileserver 一根毫毛不动，也走不到 mkfs
  say "建新活盘卷 $(val LIVEDISK_VOL)"
  docker compose run --rm --no-deps -T --entrypoint ldctl fileserver "$(val LIVEDISK_VOL)" init 1073741824
  docker compose rm -sf fileserver >/dev/null 2>&1 || true   # 让出 nbd 设备
  docker compose run --rm --no-deps -T --entrypoint bash fileserver -ec '
    nbdkit -f -U /run/ld.sock /usr/local/bin/livedisk.so vol="$VOL" cache=/var/cache/livedisk &
    until [ -S /run/ld.sock ]; do kill -0 $! || exit 1; sleep 0.2; done
    nbd-client -unix /run/ld.sock "$DEV" -b 4096 -nonetlink
    mkfs.ext4 -q -L "$VOL" -E lazy_itable_init=0,lazy_journal_init=0 "$DEV"; sync "$DEV"
    nbd-client -d "$DEV" -nonetlink; kill -TERM $!; wait $! || true'
fi

if [[ ",$(val COMPOSE_PROFILES)," == *,offline-seed,* ]]; then
  say "自带 postgres"
  docker compose up -d --wait postgres
  # schema 幂等，每次都补一遍，新增的表就跟着代码走
  docker exec -i hatch-postgres psql -q -v ON_ERROR_STOP=1 -U hatch -d hatch <agent-backend/db/schema.sql 2>&1 | grep -v NOTICE || true
fi

say "家目录服务（$HB）"
force=""
# 先存变量再匹配：pipefail 下 grep -q 提前退出会让整条管道算失败
plan=$(docker compose up -d --dry-run fileserver 2>&1)
if [[ $plan == *"hatch-fileserver Recreate"* ]] && docker exec hatch-fileserver test -x /app/prod-inside.sh 2>/dev/null; then
  # 活盘容器要被换掉时，先让它落盘并释放租约，否则新容器得等 90 秒租约过期。
  # 换不换只问 compose，不自己比哈希：判断不一致就会卸掉一个没打算换的容器的盘（彩排踩过）。
  # 卸过盘的旧容器已不能用，所以后面必须强制换新
  say "fileserver 要更换，先优雅卸载活盘"; force=--force-recreate
  docker stop hatch-runtime >/dev/null 2>&1 || true
  docker exec hatch-fileserver /app/prod-inside.sh detach || say "优雅卸载没成，新容器会等旧租约过期"
fi
docker compose up -d $force fileserver
tok=$(val HOME_API_TOKEN)
for i in $(seq 60); do
  curl -fsS -m 3 -H "X-Home-Token: $tok" "http://127.0.0.1:18083/list?path=" >/dev/null 2>&1 && break
  [ "$i" = 60 ] && { echo "fileserver 120 秒内没有就绪" >&2; docker logs --tail 30 hatch-fileserver >&2; exit 1; }
  sleep 2
done

say "其余服务"
docker compose up -d
# NFS 是 hard 挂载：fileserver 换了容器后，更早启动的 runtime 手里是旧挂载，会报 stale 或卡住
if [[ "$(docker inspect -f '{{.Created}}' hatch-fileserver)" > "$(docker inspect -f '{{.State.StartedAt}}' hatch-runtime)" ]]; then
  say "fileserver 换过，重启 runtime-cell 重挂家目录"; docker restart hatch-runtime >/dev/null
fi
docker image prune -f >/dev/null
