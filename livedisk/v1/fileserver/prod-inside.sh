#!/bin/bash
# 生产 fileserver 容器内的运维动作（docker exec 调用）。
# 优雅停机顺序：先 exec 本脚本 detach（卸载 + 让守护进程最后 flush 并释放租约），
# 再 compose stop。直接 stop 会 -9 掉守护进程：数据靠 ext4 journal 恢复，
# 但租约要等 90 秒过期才能被下一份接手。
set -euo pipefail
: "${VOL:?}" "${DEV:?}"
MNT=/export/home; CACHE=/var/cache/livedisk
case "${1:?}" in
  detach)
    # 先停两张脸：Ganesha 的 FSAL 占着导出根，不停它 umount 必然 busy；
    # homeapi 是 PID 1 杀不得，它只按需开文件，umount 时一般不碍事。
    pkill -f ganesha.nfsd || true
    sleep 2
    umount "$MNT"
    nbd-client -d "$DEV" -nonetlink >/dev/null
    pkill -TERM -x nbdkit || true
    while pgrep -x nbdkit >/dev/null; do sleep 0.1; done
    echo "已卸载并停守护（最后一次 flush 已完成）" ;;
  status)   ldctl "$VOL" status ;;
  fsck)     fsck.ext4 -fn "$DEV" ;;
  *) echo "用法: prod-inside.sh detach|status|fsck" >&2; exit 2 ;;
esac
