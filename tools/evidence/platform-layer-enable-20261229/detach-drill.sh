#!/bin/bash
# 单独验文件服务对真 R2 活盘的卸载：停 runtime → detach → 租约真的交还 → 重开 → 内容逐字节一致。
# 只用现成的 prod-inside.sh，不改活盘。任何一步不对就退出，不自动补救。
set -euo pipefail
export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock
cd "$(dirname "$0")/../../.."
F=hatch-fileserver; T0=$(date +%s)
say() { echo "[$(( $(date +%s) - T0 ))s] $*"; }
prints() { docker exec $F sh -c 'cd /export/home && find . -type f ! -name .vm-alive -print0 | sort -z | xargs -0 sha256sum' ; }
lease() { docker exec -i $F python3 - <<'PY'
import os, boto3
c = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], region_name="auto",
                 aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"])
b, vol = os.environ["R2_BUCKET"], os.environ["VOL"]
for p in c.get_paginator("list_objects_v2").paginate(Bucket=b):
    for o in p.get("Contents", []):
        if vol in o["Key"] and "lease" in o["Key"]:
            print(o["Key"], c.get_object(Bucket=b, Key=o["Key"])["Body"].read().decode())
PY
}
TOK=$(grep ^HOME_API_TOKEN= .env | cut -d= -f2-)
pending() { curl -s -m 8 -H "X-Home-Token: $TOK" localhost:18083/staged | python3 -c 'import json,sys;print(sum(r["status"]=="pending" for r in json.load(sys.stdin)["staged"]))'; }
say "排队的写：$(pending)"; [ "$(pending)" = 0 ]
prints > /tmp/home-before.sha; say "卸前文件数 $(wc -l </tmp/home-before.sha)"
say "卸前租约"; lease
docker stop -t 2 hatch-runtime >/dev/null; say "runtime 已停"
docker exec $F /app/prod-inside.sh detach; say "detach 返回 0"
docker exec $F sh -c '! grep -q nbd0 /proc/mounts && [ ! -e /sys/block/nbd0/pid ] && ! pgrep -x nbdkit' && say "盘已卸、设备已放、守护已退"
docker exec $F sh -c 'grep -v BG /var/log/livedisk.log | tail -6'
say "卸后租约"; lease
docker restart $F >/dev/null; say "fileserver 已重开"
for i in $(seq 40); do curl -fs -m 3 -H "X-Home-Token: $TOK" 'localhost:18083/list?path=.' 2>/dev/null | grep -q '"entries": \[[^]]' && break; sleep 0.5; done
say "家目录重新可读（没有等 90 秒租约过期）"
docker logs --since 60s $F 2>&1 | tail -4
docker start hatch-runtime >/dev/null
for i in $(seq 20); do docker exec hatch-runtime sh -c 'grep -q " /home nfs4" /proc/mounts' && break; sleep 0.5; done; say "runtime 已重新挂上家目录"
prints > /tmp/home-after.sha; cmp /tmp/home-before.sha /tmp/home-after.sha && say "内容逐字节一致：$(wc -l </tmp/home-after.sha) 个文件"
docker exec $F sh -c 'dmesg 2>/dev/null | grep -iE "ext4|nbd0" | tail -5' || true
