#!/bin/bash
# 沙箱自己的文件：一块大小有上限的盘（沙箱写满了也挤不到家目录的排队和留底），加上看着它的接口。
#   sandbox-files.sh mount        挂上（没有就建）
#   sandbox-files.sh serve &      接口断了就拉起来
set -euo pipefail
DIR=/export/sandbox; DISK=/export/.sandbox-disk/disk.img
case "${1:?}" in
  mount)
    mkdir -p "$DIR"
    if [ ! -f "$DISK" ]; then   # 先在旁边建好再改名：半途断电不会留下一块没格式化的
      truncate -s "${SANDBOX_DISK_SIZE:-4G}" "$DISK.new"
      mkfs.ext4 -q -m 1 -L sandbox "$DISK.new"
      mv "$DISK.new" "$DISK"
    fi
    fsck.ext4 -p "$DISK" || [ $? -le 1 ]
    mount -o loop,noatime,nodev,nosuid "$DISK" "$DIR"
    mkdir -p "$DIR/workspace" "$DIR/skills" ;;
  serve)
    while true; do
      env -u R2_ACCESS_KEY_ID -u R2_SECRET_ACCESS_KEY python3 /app/sandboxapi.py "$DIR" || true
      echo "[sandbox-files] 接口断了，重新起"; sleep 1
    done ;;
esac
