#!/bin/bash
# attach.sh：算力按需附着。默认没有任何容器为卷常驻；attach 时才拉起执行
# 环境，命令跑完自动 detach、卸载、删容器。两种语义显式二分，不许混：
#
#   attach.sh <卷> -- "<命令>"
#     【attach@head】对主干最新世代发起一次新附着：真实 livedisk 守护进程
#     挂卷，命令的写经 flush 提交成新世代，主干 head 随之前进。
#
#   attach.sh <卷> --gen N|--at 检查点 -- "<命令>"
#     【resume@<世代>】绑定指定世代的文件视图续跑：把那一代拼成本地
#     scratch 镜像、用 fuse2fs 在一次性容器里挂载，写只落 scratch，
#     退出即弃——主干 head 一步不动，外部的新世代不并入。
#
# 计时口径（Max Xu 的两段延迟）：
#   附着延迟 = 本脚本启动 → 执行环境里进程真正读到工作区第一份数据（探针读完成）
#   交接延迟 = 命令退出 → detach 完成且离线直读（ldfs）能读到完整结果
# 探针：PROBE_FILE=<卷内绝对路径> 指定附着后先读的文件（默认读根目录列表）；
# EXPECT_FILE=<卷内路径> 指定交接验收要直读到的文件（默认同 PROBE_FILE）。
set -uo pipefail
cd "$(dirname "$0")"
VOL=${1:?用法: attach.sh <卷> [--gen N|--at 检查点] -- "<命令>"}; shift
GEN=""; AT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --gen) GEN=$2; shift 2 ;;
    --at)  AT=$2;  shift 2 ;;
    --)    shift; break ;;
    *)     break ;;
  esac
done
CMD=${1:?用法: attach.sh <卷> [--gen N|--at 检查点] -- "<命令>"}
export VOL
PROBE_FILE=${PROBE_FILE:-}
EXPECT_FILE=${EXPECT_FILE:-$PROBE_FILE}
now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }
IMG=hatchos/livedisk:v1
# macOS bash 3.2 的进程替换 fd 传不进 docker（/dev/fd/63 bad fd），走临时文件，
# 与 ldfs.sh 的绕法一致；只注入 R2_*，别的口令不进容器。
# macOS bash 3.2 process-substitution fds do not survive into docker (/dev/fd/63 bad fd); use a temp env file like ldfs.sh does. Only R2_* goes into the container.
ENVF=$(mktemp); grep '^R2_' ../../.env > "$ENVF"
ENVRUN=(docker run --env-file "$ENVF")

if [ -n "$GEN" ] || [ -n "$AT" ]; then
  # ---------- resume@<世代>：隔离 scratch ----------
  SEL="--gen ${GEN:-?}"; [ -n "$AT" ] && SEL="--at $AT"
  echo "SEMANTICS: resume@${AT:-gen $GEN}（绑定旧世代视图，隔离 scratch，写不回主干）"
  C="ldscratch-$$"
  T0=$(now)
  "${ENVRUN[@]}" -d --init --privileged --memory 512m --name "$C" $IMG sleep infinity >/dev/null || exit 1
  trap 'docker rm -f "$C" >/dev/null 2>&1' EXIT
  docker exec "$C" ldfs "$VOL" assemble /tmp/scratch.img $SEL || exit 1
  # 镜像里没有 fuse2fs；特权容器里 loop 挂载拼好的镜像等价且已实测可用。
  docker exec "$C" bash -c 'mkdir -p /mnt/scratch && mount -o loop /tmp/scratch.img /mnt/scratch' || { echo "loop 挂载 scratch 失败" >&2; exit 1; }
  if [ -n "$PROBE_FILE" ]; then
    docker exec "$C" cat "/mnt/scratch$PROBE_FILE" >/dev/null || exit 1
  else
    docker exec "$C" ls /mnt/scratch >/dev/null || exit 1
  fi
  T1=$(now)
  docker exec -w /mnt/scratch "$C" bash -lc "$CMD"; RC=$?
  T2=$(now)
  docker exec "$C" bash -c 'umount /mnt/scratch' || docker exec "$C" fusermount -u /mnt/scratch || true
  docker rm -f "$C" >/dev/null; trap - EXIT
  T3=$(now)
  echo "attach_latency_s=$(python3 -c "print(f'{$T1-$T0:.3f}')")  (含拼镜像+挂载+探针读)"
  echo "exec_rc=$RC detach_s=$(python3 -c "print(f'{$T3-$T2:.3f}')")  scratch 已弃，head 未动："
  ./ldfs.sh "$VOL" head | head -3
  exit $RC
fi

# ---------- attach@head：主干最新世代 ----------
echo "SEMANTICS: attach@head（新附着于主干最新世代，写经 flush 提交）"
# 找一个空闲的 nbd 设备（VM 全局共享，不能撞 fileserver 的 nbd0 等）
DEV=""
for n in 1 2 3 4 5 6 7; do
  if ! docker run --rm --privileged $IMG bash -c "[ -e /sys/block/nbd$n/pid ]" 2>/dev/null; then DEV=/dev/nbd$n; break; fi
done
[ -n "$DEV" ] || { echo "没有空闲 nbd 设备" >&2; exit 1; }
C="ldattach-$$"
T0=$(now)
./ld.sh up "$C" "$DEV" >/dev/null || exit 1
trap './ld.sh in "$C" umount >/dev/null 2>&1; ./ld.sh in "$C" detach >/dev/null 2>&1; docker rm -f "$C" >/dev/null 2>&1' EXIT
./ld.sh in "$C" attach || exit 1
./ld.sh in "$C" mount || exit 1
if [ -n "$PROBE_FILE" ]; then
  docker exec "$C" cat "/mnt/testvol$PROBE_FILE" >/dev/null || exit 1
else
  docker exec "$C" ls /mnt/testvol >/dev/null || exit 1
fi
T1=$(now)
docker exec -w /mnt/testvol "$C" bash -lc "$CMD"; RC=$?
T2=$(now)
./ld.sh in "$C" umount
./ld.sh in "$C" detach
docker rm -f "$C" >/dev/null; trap - EXIT
T3=$(now)
# 交接验收：离线直读必须能读到命令写下的完整结果
if [ -n "$EXPECT_FILE" ]; then
  ./ldfs.sh "$VOL" cat "$EXPECT_FILE" >/dev/null || { echo "交接验收失败：ldfs 直读不到 $EXPECT_FILE" >&2; exit 1; }
fi
T4=$(now)
echo "attach_latency_s=$(python3 -c "print(f'{$T1-$T0:.3f}')")  (拉容器+守护进程+挂载+探针读)"
echo "handover_latency_s=$(python3 -c "print(f'{$T4-$T2:.3f}')")  (命令退出→detach 完成→ldfs 直读到结果；其中 detach 段 $(python3 -c "print(f'{$T3-$T2:.3f}')")s)"
echo "exec_rc=$RC"
exit $RC
