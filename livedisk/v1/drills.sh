#!/bin/bash
# 五项验收演练 + 一项附加（外人改 head）。每项都断言，任何一步不符立即非零退出。
# 用法：drills.sh init|1|2|3|4|5|extra ；证据写到 evidence/<项>.log
# init 只建新卷（VOL=<新卷名>），已存在则失败。
set -euo pipefail
cd "$(dirname "$0")"
export VOL=${VOL:-test-v1}
C=hatch-livedisk; C2=hatch-livedisk-2; DEV=/dev/nbd0; DEV2=/dev/nbd1; M=/mnt/testvol
say() { echo; echo "## [$(date +%T)] $*"; }
in_() { ./ld.sh in $C "$@"; }
sh_() { docker exec -i $C bash -c "$1"; }
gen() { in_ status | python3 -c 'import json,sys;print(json.load(sys.stdin)["generation"])'; }
# sums <本地清单>：在容器里逐个比对 sha256，数量也必须一致
sums() { local n; n=$(grep -c . "$1"); docker exec -i $C sha256sum -c - <"$1" >/tmp/ld-c.txt || { grep -v ': OK' /tmp/ld-c.txt; echo "FAIL"; exit 1; }
         echo "sha256 吻合 $(grep -c ': OK' /tmp/ld-c.txt) / $n"; [ "$(grep -c ': OK' /tmp/ld-c.txt)" = "$n" ]; }
tree() { sh_ "cd $M && find . -path ./lost+found -prune -o -printf '%y %m %U:%G %p\n' | sort; cd $M && find . -type f -print0 | sort -z | xargs -0 sha256sum"; }

d_init() {
  say "建卷 1 GiB 并格式化"; ./ld.sh up $C $DEV
  in_ init 1073741824   # 卷已存在就在这里失败，不会碰到 mkfs
  in_ attach; in_ mkfs; in_ mount; in_ status
  sh_ "cd /sys/block/nbd0/queue; echo write_cache=\$(cat write_cache) fua=\$(cat fua); df -h $M; grep -E 'OPEN|COMMIT' /var/log/livedisk.log"
}
d_1() {
  say "写图案文件并逐个 fsync"; sh_ "python3 /app/writer.py pattern $M/pattern" >evidence/pattern.sha256
  wc -l evidence/pattern.sha256; gen
  say "写负载进行中 kill -9 守护进程"
  sh_ "python3 /app/writer.py stream $M/stream" >evidence/stream.sha256 2>evidence/stream.err & w=$!
  sleep 40; sh_ "pgrep -x nbdkit"; in_ crash; sh_ "pgrep -x nbdkit || echo 守护进程已死"
  wait $w || true; cat evidence/stream.err; wc -l evidence/stream.sha256; [ -s evidence/stream.sha256 ]
  sh_ "grep COMMIT /var/log/livedisk.log | tail -1"
  g=$(gen); echo "R2 上 head 的 generation = $g"
  say "清残留 → 重启守护 → 挂载（journal 回放）"
  in_ cleanup; in_ attach
  sh_ "grep OPEN /var/log/livedisk.log | tail -1" | tee /tmp/ld-open.txt; grep -q "generation=$g " /tmp/ld-open.txt
  in_ mount; colima ssh -- sudo dmesg | grep -E 'EXT4-fs \(nbd0\)' | tail -3
  say "fsck（卸载后，只读强制全查）"; in_ umount; in_ fsck; in_ mount
  say "已 fsync 的文件逐个比对"; echo "图案文件："; sums evidence/pattern.sha256; echo "崩溃前 stream 文件："; sums evidence/stream.sha256
}
d_2() {
  tree >evidence/tree-before-2.txt
  say "正常卸载、停守护、删缓存、docker rm"; in_ umount; in_ detach
  sh_ "rm -rfv /var/cache/livedisk"; docker rm -f $C; g=$(./ld.sh up $C $DEV >/dev/null; gen)
  say "全新容器，只有 R2"; sh_ "ls -la /var/cache/livedisk 2>&1 || true"; in_ attach; in_ mount
  sh_ "grep OPEN /var/log/livedisk.log"; echo "head=$g"
  sums evidence/pattern.sha256; sums evidence/stream.sha256
  tree >/tmp/ld-tree.txt; diff evidence/tree-before-2.txt /tmp/ld-tree.txt; echo "全盘目录树（类型/权限/属主/路径）与全部文件 sha256：diff 为空，$(wc -l </tmp/ld-tree.txt) 行"
  sh_ "echo 从R2取回并验过的块: \$(grep -c '^.*GET block' /var/log/livedisk.log)，复用旧缓存的块: \$(grep -c 'CACHE block' /var/log/livedisk.log)"
  in_ umount; in_ fsck; in_ mount
}
d_3() {
  say "写集合 A → checkpoint c1"
  sh_ "mkdir $M/setA && cd $M/setA && for i in \$(seq 20); do head -c \$((i*7000)) /dev/urandom >a\$i; done; ln -s a1 link; chmod 600 a2; mkdir sub; echo hi >sub/x"
  tree >evidence/tree-A.txt; in_ checkpoint c1; in_ status
  say "写集合 B、删 A 中文件、改 A 中文件"
  sh_ "mkdir $M/setB && head -c 9000000 /dev/urandom >$M/setB/b1 && echo b >$M/setB/b2; rm $M/setA/a3 $M/setA/a4 $M/setA/sub/x; echo 改 >>$M/setA/a5; sync"
  tree >/tmp/ld-tree.txt; echo "回滚前与 A 的差异行数: $(diff evidence/tree-A.txt /tmp/ld-tree.txt | grep -c '^[<>]')"; in_ status
  say "回滚 c1"; in_ rollback c1; in_ status
  tree >/tmp/ld-tree.txt; diff evidence/tree-A.txt /tmp/ld-tree.txt; echo "回滚后与 A 的 diff 为空（$(wc -l <evidence/tree-A.txt) 行：目录树 + 全部文件 sha256）"
  in_ umount; in_ fsck; in_ mount
  say "回滚后能继续提交新的一代"; sh_ "echo after >$M/after-rollback; sync"; in_ status
}
d_4() {
  say "第一份持有租约"; sh_ "pgrep -ax nbdkit"; g=$(gen)
  ./ld.sh up $C2 $DEV2
  say "第二份（另一容器）"; if ./ld.sh in $C2 attach; then echo "FAIL 第二份居然起来了"; exit 1; else echo "→ 退出码 $?，被拒"; fi
  docker rm -f $C2
  say "第二份（同一容器、同一缓存目录）"
  if sh_ "nbdkit -f -U /run/second.sock /usr/local/bin/livedisk.so vol=$VOL cache=/var/cache/livedisk"; then echo FAIL; exit 1; else echo "→ 退出码 $?，被拒"; fi
  say "第一份不受影响"; sh_ "echo still-alive >$M/after-second; sync $M/after-second; cat $M/after-second"; echo "generation $g -> $(gen)"
}
d_5() { say "独立校验（python:3.12-slim + boto3，不含守护代码）"; in_ status; ./ld.sh verify; }
d_extra() {
  say "附加：外人动了 head.json → 下一次 flush 必须 EIO + 退出"
  tree >/tmp/ld-pre.txt; sh_ "sync"; g=$(gen)
  # 语义不变、只多一个空格：ETag 变了就算有人动过
  docker run --rm -i --env-file <(grep '^R2_' ../../.env) python:3.12-slim sh -c 'pip install -q --root-user-action=ignore --disable-pip-version-check boto3; python -' <<PY
import boto3, os
s = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], region_name="auto", aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"])
k = dict(Bucket=os.environ["R2_BUCKET"], Key="vol/$VOL/head.json")
o = s.get_object(**k); r = s.put_object(**k, Body=o["Body"].read() + b" ", IfMatch=o["ETag"]); print("head ETag", o["ETag"], "->", r["ETag"])
PY
  if sh_ "python3 -c 'import os; f=open(\"$M/fenced\",\"w\"); f.write(\"x\"); f.flush(); os.fsync(f.fileno())' 2>&1"; then echo "FAIL fsync 居然成功"; exit 1; fi
  sleep 1; sh_ "grep FATAL /var/log/livedisk.log; pgrep -x nbdkit || echo 守护进程已退出"
  [ "$(gen)" = "$g" ]; echo "head 仍在 generation $g"
  say "清残留后重挂，内容不变"; in_ cleanup; in_ attach; in_ mount; tree >/tmp/ld-tree.txt; diff /tmp/ld-pre.txt /tmp/ld-tree.txt; echo "diff 为空"
  in_ umount; in_ fsck; in_ mount
}
n=${1:?}; "d_$n" 2>&1 | tee "evidence/drill-$n.log"
