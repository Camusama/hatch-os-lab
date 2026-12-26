#!/bin/bash
# 宿主侧入口。运行时才从 ../../.env 取 R2_*，别的口令不进容器。
set -euo pipefail
cd "$(dirname "$0")"
IMG=hatchos/livedisk:v1; VOL=${VOL:-test-v1}
run() { docker run --env-file <(grep '^R2_' ../../.env) "$@"; }
case "${1:-}" in
  build)  docker build -q --memory 1200m -t $IMG . ;;
  up)     # up <容器名> </dev/nbdN>
    run -d --init --privileged --memory 512m --name "$2" -e VOL="$VOL" -e DEV="$3" $IMG ;;
  in)     # in <容器名> <inside.sh 的动作...>
    c=$2; shift 2; docker exec "$c" bash /app/inside.sh "$@" ;;
  verify) run --rm -v "$PWD/verify_bucket.py:/v.py:ro" python:3.12-slim \
            sh -c 'pip install -q --root-user-action=ignore --disable-pip-version-check boto3 && python /v.py '"$VOL" ;;
  *) echo "用法: ld.sh build | up <容器名> </dev/nbdN> | in <容器名> <动作> | verify" >&2; exit 2 ;;
esac
