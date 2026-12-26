#!/bin/bash
# 宿主侧入口。只把 .env 里的 R2_* 传进容器，别的口令不进去。
set -euo pipefail
cd "$(dirname "$0")"
IMG=hatchos/livedisk:v0
run() { docker run --env-file <(grep '^R2_' ../.env) -e VOL_PREFIX="${VOL_PREFIX:-live-vol-v0/}" "$@"; }
case "${1:-}" in
  build) docker build -q -t $IMG . ;;
  up)    # up <容器名> <nbd 设备>
    colima ssh -- sudo modprobe nbd nbds_max=4
    run -d --init --privileged --memory 512m --name "$2" -e NBD_DEV="$3" $IMG
    docker exec -d "$2" ./inside.sh daemon
    docker exec -d "$2" ./inside.sh client
    docker exec "$2" ./inside.sh ready ;;
  ls)    run --rm $IMG python3 r2.py ls ;;
  *) echo "用法: livedisk.sh build | up <容器名> </dev/nbdN> | ls" >&2; exit 2 ;;
esac
