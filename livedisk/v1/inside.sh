#!/bin/bash
# 容器内动作。环境变量：VOL 卷名，DEV nbd 设备。
set -euo pipefail
: "${VOL:?}" "${DEV:?}"
SYS=/sys/block/${DEV#/dev/}; SOCK=/run/livedisk.sock; LOG=/var/log/livedisk.log
CACHE=/var/cache/livedisk; MNT=/mnt/testvol
case "${1:?}" in
  init)     # init <字节数>：在 R2 上建一个全零的新卷（已存在则失败，绝不覆盖）
    ldctl "$VOL" init "$2" ;;
  mkfs)     # 只有显式调用才会格式化
    mkfs.ext4 -q -L "$VOL" -E lazy_itable_init=0,lazy_journal_init=0 "$DEV"; sync "$DEV" ;;
  attach)
    if [ -e "$SYS/pid" ]; then echo "$DEV 已被占用" >&2; exit 1; fi
    rm -f $SOCK; touch $LOG; from=$(($(wc -l <$LOG) + 1))
    # -f：Go 运行时不能跨 fork 存活。
    # 外面这层 bash 必须留着当父进程：nbdkit 1.32.5 不管给没给 --exit-with-parent 都会设
    # PDEATHSIG（server/main.c:575），由本脚本直接启动的话，脚本一退出它就收到 SIGTERM。
    # shellcheck disable=SC2016
    setsid bash -c '"$@"; echo "守护进程退出，rc=$?"' _ \
      nbdkit -f -U $SOCK /usr/local/bin/livedisk.so vol="$VOL" cache=$CACHE >>$LOG 2>&1 </dev/null &
    pid=$!
    until [ -S $SOCK ]; do
      if ! kill -0 $pid 2>/dev/null; then echo "守护进程没起来：" >&2; tail -n +$from $LOG >&2; exit 1; fi
      sleep 0.1
    done
    # nbd 的 netlink 接口只在宿主 net namespace 可用，容器里走 ioctl
    nbd-client -unix $SOCK "$DEV" -b 4096 -nonetlink
    # 内核若不知道这块盘有易失缓存，就根本不会发 FLUSH，整个设计便失效
    [ "$(cat "$SYS/queue/write_cache")" = "write back" ] || { echo "$DEV 没有启用 flush" >&2; bash "$0" detach; exit 1; } ;;
  mount)    mkdir -p $MNT; mount -t ext4 "$DEV" $MNT ;;
  umount)   umount $MNT ;;
  detach)   # 正常停：断开 → SIGTERM → 等它最后 flush 并释放租约
    nbd-client -d "$DEV" -nonetlink >/dev/null
    pkill -TERM -x nbdkit || true
    while pgrep -x nbdkit >/dev/null; do sleep 0.1; done ;;
  crash)    pkill -KILL -x nbdkit ;;
  cleanup)  # 守护进程死后拆掉残留挂载，绝不在原挂载上续命
    umount $MNT 2>/dev/null || umount -l $MNT 2>/dev/null || true
    nbd-client -d "$DEV" -nonetlink >/dev/null 2>&1 || true
    for _ in $(seq 50); do [ -e "$SYS/pid" ] || exit 0; sleep 0.2; done
    echo "$DEV 仍被占用" >&2; exit 1 ;;
  fsck)     fsck.ext4 -fn "$DEV" ;;
  checkpoint)   # 冻结 ext4（journal 清空、全部落盘）→ flush → 给当前代命名 → 解冻
    fsfreeze -f $MNT; trap 'fsfreeze -u $MNT' EXIT
    sync "$DEV"; ldctl "$VOL" checkpoint "$2" ;;
  rollback)     # 卸载 → 停守护 → CAS 拨回 head → 重挂
    bash "$0" umount; bash "$0" detach; ldctl "$VOL" rollback "$2" $CACHE; bash "$0" attach; bash "$0" mount ;;
  status)   ldctl "$VOL" status ;;
  *) echo "用法: inside.sh init|mkfs|attach|mount|umount|detach|crash|cleanup|fsck|checkpoint|rollback|status" >&2; exit 2 ;;
esac
