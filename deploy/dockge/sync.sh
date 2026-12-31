#!/bin/bash
# 把仓库的 compose 文件同步给 :5002 的 Dockge（它靠这份副本列出有哪些服务；状态是现查容器的，不看副本）。
#   deploy/dockge/sync.sh           同步
#   deploy/dockge/sync.sh --check   只比对，不一致退出码 1
# 主文件先过一遍 view.py，把不在这台 VM 里的文件服务标出来，补上挂 R2 的那个容器。
# 不带 .env：副本里没有口令，Dockge 也就没法拿它部署。
set -euo pipefail
cd "$(dirname "$0")/../.."
export DOCKER_HOST="unix://$HOME/.colima-hatch/default/docker.sock"
dest=/mnt/lima-colima/dockge-hatch/stacks/hatch-os-lab
bad=0
seen() { if [ "$1" = docker-compose.yml ]; then python3 deploy/dockge/view.py < "$1"; else cat "$1"; fi; }
for f in docker-compose.yml docker-compose.override.yml; do
  want="$(seen "$f")"
  [ "${1:-}" = --check ] || printf '%s\n' "$want" | docker exec -i dockge-hatch sh -c "cat > $dest/$f"
  if [ "$(docker exec dockge-hatch cat "$dest/$f")" = "$want" ]; then echo "一致    $f"; else echo "不一致  $f"; bad=1; fi
done
exit $bad
