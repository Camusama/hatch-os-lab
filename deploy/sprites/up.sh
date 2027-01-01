#!/bin/bash
# 在 Sprites 机器里用 root 跑，可重复：装 Docker、补口令、构建、起齐各间。代码先放到 /opt/hatch-os-lab。
# 口令和数据库都是这台机器自己生成的，和别处的那几套互不相干。
set -euo pipefail
cd "$(dirname "$0")/../.."
HOME_DIR=/mnt/hatch-home/live/home
say() { echo "[$SECONDS 秒] $*"; }

command -v docker >/dev/null || {
  say "装 Docker"; export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq; apt-get install -y -qq docker.io docker-compose-v2 docker-buildx >/dev/null
}
umask 077; touch .env
has() { grep -q "^$1=" .env; }
has COMPOSE_FILE || cat >>.env <<'T'
COMPOSE_PROJECT_NAME=hatch-os-lab
COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml:deploy/sprites/compose.sprites.yml
T
tools/gen_secrets.sh
has POSTGRES_PASSWORD || { pw=$(openssl rand -hex 24); printf 'POSTGRES_PASSWORD=%s\nLAB_PG_DSN=postgresql://hatch:%s@postgres:5432/hatch\n' "$pw" "$pw" >>.env; }
has FILES_URL_INSIDE || echo FILES_URL_INSIDE=http://notes:18083 >>.env
mkdir -p /opt/hatch-notes   # 只读你的文件的临时凭证放这里，由后台送来
umask 022

say "构建"; docker compose build -q
if [ ! -d $HOME_DIR/workspace ]; then   # 全新的 ~：先放上系统给新用户的那几个文件
  mkdir -p $HOME_DIR
  docker run --rm --network none -v $HOME_DIR:/h hatchos/sandbox:2.0 sh -c 'cp -an /etc/skel/. /h && mkdir -p /h/workspace /h/skills /h/.local/bin'
fi
say "数据库"; docker compose up -d --wait --quiet-pull postgres
docker compose run --rm --no-deps -T -v "$PWD/db:/db:ro" --entrypoint python3 sentinel /db/migrate.py
say "起齐各间"; docker compose up -d
say "好了"
