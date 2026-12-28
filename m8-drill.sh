#!/bin/bash
# M8 演练：家目录即服务（EFS 形态的本机实现）。
# 断言：runtime 的 /home 是从 hatch-fileserver 以 NFSv4 挂来的网络文件系统；
# 从 runtime 写的文件在服务端立刻可见；runtime 杀掉重建后自动重新挂载、
# 数据完好；文件服务与 VM 生命周期互相独立。
cd ~/hatch-os-lab || exit 1
export PATH=/opt/homebrew/bin:$PATH
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
EV=/tmp/m8-evidence.log
: > "$EV"
say() { echo "[$(date +%T)] $*" | tee -a "$EV"; }
TAG="M8-$(date +%H%M%S)"

say "=== M8 演练开始 tag=$TAG ==="
docker compose up -d --build fileserver runtime-cell >> "$EV" 2>&1
sleep 5
MNT=$(docker exec hatch-runtime sh -c "grep ' /home ' /proc/mounts" 2>/dev/null)
case "$MNT" in
  *nfs*) say "PASS /home 是 NFS 挂载: $(echo "$MNT" | cut -c1-70)" ;;
  *) say "FAIL /home 不是 NFS: $MNT"; exit 1 ;;
esac
docker exec hatch-runtime sh -c "echo $TAG > /home/m8-proof.txt"
SRV=$(docker exec hatch-fileserver cat /export/home/m8-proof.txt 2>/dev/null)
[ "$SRV" = "$TAG" ] && say "PASS runtime 写的文件在文件服务端立刻可见（网络存储，不是本地盘）" \
                    || say "FAIL 服务端看不到 runtime 写的文件"
OLD=$(docker exec hatch-runtime cat /home/m7-keepsake.txt 2>/dev/null)
[ -n "$OLD" ] && say "PASS 旧家目录数据已迁移并可读: $OLD" || say "FAIL 旧数据缺失"

say "-- 杀掉 runtime（VM），文件服务不动，重建"
docker compose kill runtime-cell >> "$EV" 2>&1
docker compose rm -f runtime-cell >> "$EV" 2>&1
docker compose up -d runtime-cell >> "$EV" 2>&1
sleep 6
BACK=$(docker exec hatch-runtime cat /home/m8-proof.txt 2>/dev/null)
LOG=$(docker logs hatch-runtime 2>&1 | grep -c "mounted from hatch-fileserver" || true)
[ "$BACK" = "$TAG" ] && say "PASS 新 VM 开机自动挂载、文件完好: $BACK" || say "FAIL 重建后文件读不到"
[ "$LOG" -ge 1 ] && say "PASS entrypoint 挂载日志在（开机装配）" || say "FAIL 无挂载日志"
say "=== M8 演练结束 ==="
