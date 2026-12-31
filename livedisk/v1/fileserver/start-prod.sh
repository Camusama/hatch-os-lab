#!/bin/bash
# 生产 fileserver 启动：先把 livedisk 卷挂到 /export/home，再起 fileserver 的两张脸
# （Ganesha NFS + homeapi），顺序和理由同 services/fileserver/own_disk/start.sh。
# 环境变量：VOL 卷名（如 home-prod），DEV nbd 设备（如 /dev/nbd0），R2_* 凭据。
set -euo pipefail
: "${VOL:?}" "${DEV:?}"
SYS=/sys/block/${DEV#/dev/}; SOCK=/run/livedisk.sock; LOG=/var/log/livedisk.log
CACHE=/var/cache/livedisk; MNT=/export/home
mkdir -p "$MNT" /export/.checkpoints /var/run/ganesha

if [ -e "$SYS/pid" ]; then echo "$DEV 已被占用" >&2; exit 1; fi
rm -f $SOCK; touch $LOG
# 同 inside.sh：外面这层 bash 必须留着当父进程（nbdkit 的 PDEATHSIG 行为），
# 本脚本最后 exec 成 homeapi，setsid 的 bash 会过继给它继续活着。
setsid bash -c '"$@"; echo "守护进程退出，rc=$?"' _ \
  nbdkit -f -U $SOCK /usr/local/bin/livedisk.so vol="$VOL" cache=$CACHE >>$LOG 2>&1 </dev/null &
pid=$!
until [ -S $SOCK ]; do
  if ! kill -0 $pid 2>/dev/null; then echo "守护进程没起来：" >&2; tail -20 $LOG >&2; exit 1; fi
  sleep 0.1
done
nbd-client -unix $SOCK "$DEV" -b 4096 -nonetlink
# 内核若不知道这块盘有易失缓存，就根本不会发 FLUSH，整个设计便失效
[ "$(cat "$SYS/queue/write_cache")" = "write back" ] || { echo "$DEV 没有启用 flush" >&2; exit 1; }
mount -t ext4 "$DEV" "$MNT"
echo "[start-prod] $VOL 已挂到 $MNT（generation 见 $LOG）"

ganesha.nfsd -f /etc/ganesha/ganesha.conf -L STDERR &
sleep 3
exec python3 /app/homeapi.py
