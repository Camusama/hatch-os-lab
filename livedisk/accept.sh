#!/bin/bash
# 验收：1 建盘写入 → 2 全删 → 3 全新容器只凭 R2 重挂 → 4 kill -9 崩溃恢复。
# 任何一步不符即停。前缀非空时第 1 步拒绝执行（不覆盖已有的盘）。
set -euo pipefail
cd "$(dirname "$0")"
EV=${EV:-$(mktemp -d /tmp/livedisk-ev.XXXX)}; mkdir -p "$EV"; echo "证据目录 $EV"
say() { printf '\n=== %s\n' "$*"; }
in_() { local c=$1; shift; docker exec "$c" ./inside.sh "$@"; }
sums() { docker exec "$1" sh -c "cd /mnt/live && $2"; }

step1() {
  say "1 建盘并写入"
  ./livedisk.sh ls | grep -q '^# 0 objects' || { echo "前缀非空，拒绝 mkfs"; exit 1; }
  ./livedisk.sh up livedisk-a /dev/nbd0
  in_ livedisk-a mkfs
  in_ livedisk-a mount
  write_files
}
write_files() {
  say "1b 写入 50MiB 随机文件 + 100 个小文件"
  sums livedisk-a 'dd if=/dev/urandom of=big.bin bs=1M count=50 status=none; mkdir -p small
    for i in $(seq 1 100); do head -c $((i*137)) /dev/urandom > small/f$i.bin; done; sync -f .'
  sums livedisk-a 'find . -type f | sort | xargs sha256sum' > "$EV/manifest.sha256"
  echo "清单行数 $(wc -l < "$EV/manifest.sha256")；样本："; head -3 "$EV/manifest.sha256"
  in_ livedisk-a stats
}
step2() {
  say "2 sync + 卸载 + 停守护进程 + 删缓存 + 删容器"
  in_ livedisk-a umount; in_ livedisk-a detach
  docker exec livedisk-a sh -c 'ls -ls /var/cache/r2disk.img; rm -v /var/cache/r2disk.img; pgrep -l nbd || echo "无 nbd 进程"'
  docker rm -f livedisk-a
  docker ps -a --filter name=livedisk --format '{{.Names}}' | grep . && exit 1 || echo "无 livedisk 容器残留"
}
step3() {
  say "3 全新容器（换 /dev/nbd1，避开任何内核页缓存）只凭 R2 重挂"
  ./livedisk.sh up livedisk-b /dev/nbd1
  docker exec livedisk-b fsck.ext4 -n /dev/nbd1
  docker exec livedisk-b fsck.ext4 -f -n /dev/nbd1
  in_ livedisk-b mount
  docker exec -i livedisk-b sh -c 'cd /mnt/live && sha256sum -c -' < "$EV/manifest.sha256" > "$EV/check3.txt"
  echo "OK 行数: $(grep -c ': OK$' "$EV/check3.txt")；非 OK: $(grep -vc ': OK$' "$EV/check3.txt" || true)"
  # crash/ 是第 4 步留下的，复验时排除；diff 非空即失败退出
  sums livedisk-b 'find . -type f -not -path "./crash/*" | sort | xargs sha256sum' | diff - "$EV/manifest.sha256"
  echo "清单 diff 为空"
  in_ livedisk-b stats
}
step4() {
  say "4 挂载状态、fsync 写入进行中 kill -9 守护进程"
  (docker exec livedisk-b python3 crashwriter.py /mnt/live/crash > "$EV/acked.sha256" 2> "$EV/writer.err" || true) &
  sleep 25
  docker exec livedisk-b sh -c 'echo "被杀前最后几条:"; tail -3 /var/log/r2disk.log; pkill -KILL -x nbdkit; sleep 1; pgrep -l nbdkit || echo "nbdkit 已死"'
  wait
  cat "$EV/writer.err"; echo "已应答（fsync 返回成功）的文件数: $(wc -l < "$EV/acked.sha256")"
  docker exec livedisk-b sh -c 'umount /mnt/live && echo "旧挂载已卸（设备已断，写不出去）"' || true
  docker rm -f livedisk-b
  colima ssh -- sudo dmesg | grep nbd1 | tail -12

  say "4b 全新容器重挂"
  ./livedisk.sh up livedisk-c /dev/nbd2
  docker exec livedisk-c sh -c 'dumpe2fs -h /dev/nbd2 2>/dev/null | grep -E "features|state"'
  echo "--- 恢复前 fsck -n"; docker exec livedisk-c fsck.ext4 -f -n /dev/nbd2 || echo "fsck 退出码 $?"
  in_ livedisk-c mount
  echo "--- 内核日志"; colima ssh -- sudo dmesg | grep nbd2 | tail -8
  echo "--- 原 101 个文件"
  docker exec -i livedisk-c sh -c 'cd /mnt/live && sha256sum -c -' < "$EV/manifest.sha256" > "$EV/check4.txt" || true
  echo "OK: $(grep -c ': OK$' "$EV/check4.txt")；非 OK: $(grep -vc ': OK$' "$EV/check4.txt" || true)"
  echo "--- 崩溃前已 fsync 的文件"
  docker exec -i livedisk-c sha256sum -c - < "$EV/acked.sha256" > "$EV/check4-acked.txt" || true
  echo "OK: $(grep -c ': OK$' "$EV/check4-acked.txt")；非 OK: $(grep -vc ': OK$' "$EV/check4-acked.txt" || true)"
  sums livedisk-c 'echo "crash/ 下实际文件数: $(ls crash | wc -l)"; ls -l crash | tail -2'
  in_ livedisk-c umount
  echo "--- 恢复并卸载后 fsck"
  docker exec livedisk-c fsck.ext4 -n /dev/nbd2 || echo "fsck 退出码 $?"
  docker exec livedisk-c fsck.ext4 -f -n /dev/nbd2 || echo "fsck 退出码 $?"
  in_ livedisk-c stats
  in_ livedisk-c detach; docker rm -f livedisk-c
}
step5() { say "5 R2 对象清单"; ./livedisk.sh ls > "$EV/objects.txt"; head -8 "$EV/objects.txt"; echo ...; tail -4 "$EV/objects.txt"; }

for s in "${@:-1 2 3 4 5}"; do for n in $s; do if [ "$n" = 1b ]; then write_files; else "step$n"; fi; done; done
