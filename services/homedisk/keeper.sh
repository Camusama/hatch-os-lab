#!/bin/sh
# hatch-home 容器的主程序：守着 HatchOS VM 的家目录 ~。
# 第一次挂、换凭证、留底都由后台进来做（agent-backend/src/integrations/home_disk.py 把 home_disk.py 放进 /opt/hatch）。
# 这里只管三件事：重新起来时把上次那块盘挂回去，停之前把没传完的传完，挂载程序死了就退出，由 Docker 拉起来重新挂。
#
# 挂好的 ~ 经 /mnt/hatch-home/live/home 给沙箱。live 是一层内存盘：整台突然重启后它跟着没，
# 沙箱找不到文件夹就起不来，不会拿一个空文件夹冒充，把东西写进虚拟机自己的盘。
LAB=/opt/hatch
LIVE=/export/live

disk() {
  tool=$(ls -t $LAB/home-disk-*.py 2>/dev/null | head -1)   # 后台最近放进来的那一份
  [ -z "$tool" ] || [ ! -e $LAB/home/config.json ] || python3 -I "$tool" "$@"
}
clear_up() { while umount -R -l $LIVE 2>/dev/null; do :; done; }
leave() {
  disk rest
  clear_up
  exit 0
}

if [ "$1" = flush ]; then   # 整台要停了，先尽量传完。传不完（比如没网）也不拦：没传的还在缓存盘上，下次开机接着传
  disk publish 60 || true
  exit 0
fi

trap leave TERM INT
[ -s $LAB/machine ] || cat /proc/sys/kernel/random/uuid > $LAB/machine   # 缓存盘还是这一块，就还是这台机器
mount --make-rprivate $LAB   # 里面挂着的那块盘别漏到外面去，不然这个缓存盘删不掉
mkdir -p $LIVE
clear_up
mount -t tmpfs -o size=64k,mode=755 hatch-home $LIVE
disk up || echo "没挂上，等后台来重新挂"
while :; do
  sleep 3 &
  wait $!
  if [ -e $LIVE/home ] && ! stat -f $LIVE/home >/dev/null 2>&1; then
    echo "挂载程序没了"
    clear_up
    exit 1
  fi
done
