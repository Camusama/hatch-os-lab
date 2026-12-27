#!/usr/bin/env bash
# Fly.io Sprites 本尊 demo —— 一键可重跑
#
# 流程: 预检 → 创建 Sprite → 写文件+跑小程序 → 打检查点 → 改/删文件 →
#       恢复检查点并逐字节验 → stop/start 验持久 → 从检查点 Fork 并验独立性 → 销毁止损
#
# 用法:
#   ./run-demo.sh              # 全流程, 结束默认销毁 (KEEP=1 则保留)
#   SPRITE_NAME=xxx ./run-demo.sh
#   KEEP=1 ./run-demo.sh       # 跑完不销毁 (醒着和盘都计费, 慎用)
#
# 每步真实输出与耗时都写进 evidence/run-<时间>.log
# 前置: 本机已 `fly auth login`, 且 org 已在 dashboard 开通 Sprites:
#       https://fly.io/dashboard/<org>/sprites
set -uo pipefail

NAME="${SPRITE_NAME:-hatch-sprites-demo}"
FORK_NAME="${FORK_NAME:-${NAME}-fork}"
KEEP="${KEEP:-0}"
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG="$HERE/evidence/run-$(date +%Y%m%d-%H%M%S).log"
mkdir -p "$HERE/evidence"
exec > >(tee -a "$LOG") 2>&1

echo "# Sprites demo run — $(date) — sprite=$NAME log=$LOG"

step() { echo; echo "=== [$1] $(date '+%H:%M:%S') $2 ==="; }
# timed <label> <cmd...> : 打印命令, 计时执行, 返回其 exit code
timed() { local label="$1"; shift; local t0=$SECONDS; echo "+ $*"; "$@"; local rc=$?; echo "--- [$label] 耗时 $((SECONDS - t0))s exit=$rc"; return $rc; }
sx() { fly sprites exec -s "$NAME" -- bash -lc "$1"; }   # 在原机里跑
fx() { fly sprites exec -s "$FORK_NAME" -- bash -lc "$1"; } # 在 Fork 机里跑

fail() { echo "DEMO_FAIL: $1"; exit 1; }

# ---------- 0. 预检 ----------
step 0 "预检: fly 版本 / 登录账号 / Sprites 是否开通"
fly version || fail "fly CLI 不可用"
fly auth whoami || fail "未登录"
if ! fly sprites list > /tmp/sprites-list.out 2>&1; then
  cat /tmp/sprites-list.out
  if grep -q "sprites not enabled" /tmp/sprites-list.out; then
    echo "BLOCKED: 这个 org 还没开通 Sprites。去 dashboard 开通后重跑本脚本:"
    echo "  https://fly.io/dashboard/marquez-yang/sprites"
    exit 2
  fi
  fail "fly sprites list 失败 (见上)"
fi
cat /tmp/sprites-list.out

# 若同名残留, 先销毁保证可重跑
if fly sprites info -s "$NAME" >/dev/null 2>&1; then
  echo "(同名 Sprite 已存在, 先销毁)"
  fly sprites destroy -s "$NAME" --yes --wait || true
fi
if fly sprites info -s "$FORK_NAME" >/dev/null 2>&1; then
  fly sprites destroy -s "$FORK_NAME" --yes --wait || true
fi

# ---------- 1. 创建 ----------
step 1 "创建 Sprite: $NAME"
timed create fly sprites create --skip-console "$NAME" || fail "create 失败"
fly sprites info -s "$NAME" || true

# ---------- 2. 写文件 + 跑小程序 ----------
step 2 "写入带哈希标记的文件, 并跑一个小程序证明是真机"
timed seed sx 'mkdir -p ~/demo-data && cd ~/demo-data &&
  printf "sprites-demo file A v1\n" > a.txt &&
  seq 1 5000 > b.txt &&
  echo "seeded at $(date -u)" &&
  uname -a && python3 --version &&
  python3 -c "print(\"python works:\", sum(range(101)))" &&
  sha256sum a.txt b.txt' || fail "seed 失败"
HASH_A=$(sx 'sha256sum ~/demo-data/a.txt' | awk '{print $1}')
HASH_B=$(sx 'sha256sum ~/demo-data/b.txt' | awk '{print $1}')
echo "记录哈希: a.txt=$HASH_A b.txt=$HASH_B"
[ -n "$HASH_A" ] && [ -n "$HASH_B" ] || fail "没取到哈希"

# ---------- 3. 检查点 ----------
step 3 "打检查点"
timed checkpoint fly sprites checkpoint create -s "$NAME" --comment "demo baseline" --json \
  | tee /tmp/ckpt.json || fail "checkpoint create 失败"
VER=$(python3 -c "import json,sys; d=json.load(open('/tmp/ckpt.json')); print(d.get('version') or d.get('id') or '')" 2>/dev/null)
if [ -z "$VER" ]; then
  # 回退: 从 list 第一行取版本号 (形如 v3)
  VER=$(fly sprites checkpoint list -s "$NAME" 2>/dev/null | awk 'NR>1 && $1 ~ /^v[0-9]+$/ {print $1; exit}')
fi
echo "检查点版本: $VER"
fly sprites checkpoint list -s "$NAME" || true
[ -n "$VER" ] || fail "没解析出检查点版本"

# ---------- 4. 破坏 ----------
step 4 "改/删文件 (模拟 agent 把环境搞坏)"
sx 'cd ~/demo-data && rm a.txt && echo "corrupted" >> b.txt && echo "new file after checkpoint" > c.txt && ls -la' || fail "破坏步骤失败"

# ---------- 5. 恢复 ----------
step 5 "恢复检查点 $VER"
timed restore fly sprites restore -s "$NAME" --yes "$VER" || fail "restore 失败"

# ---------- 6. 逐字节验恢复 ----------
step 6 "验证文件回到检查点状态"
NOW_A=$(sx 'sha256sum ~/demo-data/a.txt 2>/dev/null' | awk '{print $1}')
NOW_B=$(sx 'sha256sum ~/demo-data/b.txt 2>/dev/null' | awk '{print $1}')
echo "恢复后哈希: a.txt=$NOW_A b.txt=$NOW_B"
[ "$NOW_A" = "$HASH_A" ] && echo "PASS a.txt 哈希一致" || echo "FAIL a.txt 哈希不一致"
[ "$NOW_B" = "$HASH_B" ] && echo "PASS b.txt 哈希一致" || echo "FAIL b.txt 哈希不一致"
if sx 'test ! -e ~/demo-data/c.txt'; then echo "PASS c.txt (检查点后新建) 已消失"; else echo "FAIL c.txt 还在"; fi

# ---------- 7. stop/start 持久性 ----------
step 7 "stop (冷) 后 start, 验文件还在"
timed stop fly sprites stop --cold --yes "$NAME" || echo "(stop --cold 失败, 继续试 start)"
timed start fly sprites start "$NAME" || fail "start 失败"
NOW_A2=$(sx 'sha256sum ~/demo-data/a.txt 2>/dev/null' | awk '{print $1}')
[ "$NOW_A2" = "$HASH_A" ] && echo "PASS 冷启动后 a.txt 完好" || echo "FAIL 冷启动后 a.txt 哈希变了: $NOW_A2"

# ---------- 8. Fork ----------
step 8 "从检查点 $VER Fork 出 $FORK_NAME, 验独立性"
FORK_OK=0
if timed fork fly sprites fork "$NAME" --checkpoint "$VER" --name "$FORK_NAME"; then
  FORK_OK=1
  F_HASH=$(fx 'sha256sum ~/demo-data/a.txt 2>/dev/null' | awk '{print $1}')
  [ "$F_HASH" = "$HASH_A" ] && echo "PASS Fork 机 a.txt 与检查点一致" || echo "FAIL Fork 机 a.txt 哈希: $F_HASH"
  fx 'echo "only in fork" > ~/demo-data/fork-only.txt' || true
  if sx 'test ! -e ~/demo-data/fork-only.txt'; then echo "PASS Fork 里的改动不影响原机"; else echo "FAIL 原机出现了 Fork 的文件"; fi
else
  echo "FORK_FAILED: fork 没跑通 (账号/套餐/版本限制?), 见上方输出"
fi

# ---------- 9. 清理 ----------
step 9 "清理"
if [ "$KEEP" = "1" ]; then
  echo "KEEP=1: 保留 $NAME (和 Fork, 若有)。注意: 醒着计费, 盘留着也按月计费。"
else
  [ "$FORK_OK" = "1" ] && { timed destroy-fork fly sprites destroy -s "$FORK_NAME" --yes --wait || echo "(fork 销毁失败, 请手动: fly sprites destroy -s $FORK_NAME --yes)"; }
  timed destroy fly sprites destroy -s "$NAME" --yes --wait || echo "(销毁失败, 请手动: fly sprites destroy -s $NAME --yes)"
fi

echo
echo "# demo 结束 — $(date)"
