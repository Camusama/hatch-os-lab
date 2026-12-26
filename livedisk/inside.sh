#!/bin/bash
# 容器内动作。NBD_DEV 指定用哪个 nbd 设备。
set -euo pipefail
DEV=${NBD_DEV:-/dev/nbd0}; SOCK=/run/r2disk.sock; LOG=/var/log/r2disk.log; MNT=/mnt/live
SYS=/sys/block/${DEV#/dev/}
case "${1:?}" in
  daemon)   # 前台常驻，用 docker exec -d 起（exec 会话结束会带走它的后台进程）
    rm -f $SOCK; exec nbdkit -f -U $SOCK python /app/r2disk.py >>$LOG 2>&1 ;;
  client)   # 前台常驻。nbd 的 netlink 接口只在宿主 net namespace 可用，容器里走 ioctl
    if [ -e "$SYS/pid" ]; then echo "$DEV 已被占用" >>$LOG; exit 1; fi
    for _ in $(seq 100); do [ -S $SOCK ] && break; sleep 0.1; done
    exec nbd-client -unix $SOCK "$DEV" -b 4096 -nonetlink -nofork >>$LOG 2>&1 ;;
  ready)
    for _ in $(seq 100); do
      if [ "$(cat "$SYS/size")" -gt 0 ] && [ -e "$SYS/pid" ]; then
        echo 1024 > "$SYS/queue/max_sectors_kb"   # 尽量攒成整块写
        echo "$DEV 就绪，$(blockdev --getsize64 "$DEV") 字节"; exit 0
      fi
      sleep 0.1
    done
    echo "$DEV 没起来：" >&2; cat $LOG >&2; exit 1 ;;
  mkfs)   # 只有显式调用才会格式化；挂载路径绝不自动 mkfs
    mkfs.ext4 -L live-vol-v0 -E nodiscard,lazy_itable_init=0,lazy_journal_init=0 "$DEV" ;;
  mount)  mkdir -p $MNT; mount -t ext4 "$DEV" $MNT; findmnt -n $MNT ;;
  umount) sync -f $MNT; umount $MNT ;;
  detach)
    nbd-client -d "$DEV" -nonetlink
    pkill -TERM -x nbdkit || true
    while pgrep -x nbdkit >/dev/null; do sleep 0.1; done ;;
  stats)  echo "GET=$(grep -c ^GET $LOG || true) (其中404=$(grep -c '404->zero' $LOG || true)) PUT=$(grep -c ^PUT $LOG || true)" ;;
  *) echo "用法: inside.sh daemon|client|ready|mkfs|mount|umount|detach|stats" >&2; exit 2 ;;
esac
