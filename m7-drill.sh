#!/bin/bash
# M7 演练：持久化与换机恢复。
# 剧本：长任务（20 步）跑到一半，看守进程在第 8 步落地瞬间冻住 edge/sentinel
# （在途步骤进入"状态未知"），随即整台拆掉"VM"；编排层（在宿主机上、VM 之外）
# 等待并自动续跑；新"VM"从镜像全新构建、挂回同一组卷；恢复时先核对远端真实
# 状态（peer 信箱），任务恰好一次做完；三块持久数据（家目录 / postgres /
# 安全盒）完好，容器层里的临时文件随旧 VM 消失。
#
# 前置（2026-12-26 起）：本地 postgres 在 profile offline-seed 里，默认不启动。
# 本脚本读写它，还要连它一起拆掉重建，所以先起它，再带着 profile 跑整个脚本：
#   docker compose --profile offline-seed up -d postgres
#   COMPOSE_PROFILES=offline-seed ./m7-drill.sh
# 它只是演练夹具，系统状态的权威在托管 PG。
cd ~/hatch-os-lab || exit 1
export PATH=/opt/homebrew/bin:$PATH
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
MAIN_TOK=$(sed -n 's/^MAIN_AGENT_TOKEN=//p' .env)   # 读收件箱要主 agent 口令
EV=/tmp/m7-evidence.log
: > "$EV"
say() { echo "[$(date +%T)] $*" | tee -a "$EV"; }
TAG="M7-$(date +%H%M%S)"
PSQL() { docker exec hatch-postgres psql -U hatch -d hatch -tAc "$1" 2>/dev/null | tr -d ' '; }
STEPS=20
FREEZE_AT=8

say "=== M7 演练开始 tag=$TAG ==="
say "-- 阶段 0：全栈拉起（含 postgres），等健康并验表"
docker compose up -d --build >> "$EV" 2>&1
for i in $(seq 1 40); do [ "$(PSQL 'SELECT 1')" = "1" ] && break; sleep 2; done
CONN=$(PSQL 'SELECT count(*) FROM connections')
say "postgres 就绪；connections 行数: $CONN"
[ "$CONN" = "2" ] || { say "FAIL postgres 表不存在或种子缺失，演练中止"; exit 1; }

say "-- 文件地图（问题 4 的现场版）"
for v in home_data pg_data authd_secrets state_data bob_mail; do
  say "卷 hatch-os-lab_$v -> $(docker volume inspect -f '{{.Mountpoint}}' hatch-os-lab_$v)"
done
say "编排层账本: ~/hatch-os-lab/teaching-orchestrator/state.json（在宿主机上，不在任何容器里）"

say "-- 阶段 1：种下持久数据 + 一个容器层临时文件"
docker exec hatch-runtime sh -c "echo '家当 $(date)' > /home/m7-keepsake.txt"
docker exec hatch-runtime sh -c "echo scratch > /m7-scratch.txt"
TOK=$(sed -n 's/^VAULT_ADMIN_TOKEN=//p' .env)   # 口令只在仓库根 .env
AUTH_BEFORE=$(curl -s -m 8 http://localhost:18081/admin/entries -H "X-Admin-Token: $TOK" | python3 -c "import json,sys; print(len(json.load(sys.stdin).get('entries', [])))")
say "家目录文件 /home/m7-keepsake.txt 已写入（home_data 卷）"
say "容器层临时文件 /m7-scratch.txt 已写入（runtime 容器可写层，不在任何卷上）"
say "安全盒条目数（拆机前）: $AUTH_BEFORE"

say "-- 阶段 2：长任务开跑（$STEPS 步），看守在第 $FREEZE_AT 步落地时冻住管线"
TASK=""
for i in $(seq -w 1 $STEPS); do
  [ -n "$TASK" ] && TASK="$TASK；"
  TASK="${TASK}让 Bob 说：$TAG-$i"
done
rm -f /tmp/m7-landed.txt
python3 tools/m7_watcher.py "$TAG" "$FREEZE_AT" > /tmp/m7-watcher.log 2>&1 &
WATCH=$!
python3 teaching-orchestrator/orchestrator.py "$TASK" > /tmp/m7-orch.log 2>&1 &
ORCH=$!
wait $WATCH
RECORDED=$(wc -l < /tmp/m7-landed.txt 2>/dev/null | tr -d ' ')
[ -z "$RECORDED" ] && RECORDED=0
say "看守报告: $(cat /tmp/m7-watcher.log)；已落地 $RECORDED 步"
if [ "$RECORDED" -ge "$STEPS" ]; then
  say "FAIL 任务在冻住前已跑完，没造出中途状态"
  wait $ORCH
  exit 1
fi
while IFS= read -r P; do
  PSQL "INSERT INTO messages(payload) VALUES ('$P') ON CONFLICT DO NOTHING" > /dev/null
done < /tmp/m7-landed.txt
say "送达记录 $RECORDED 行已写入 postgres；拆 VM"
docker compose kill >> "$EV" 2>&1
docker compose down >> "$EV" 2>&1
say "VM 已拆。等 8 秒看编排层反应"
sleep 8
WAITS=$(grep -c '等待' /tmp/m7-orch.log || true)
say "编排层等待行数: $WAITS（它还活着，在宿主机上等 VM 回来）"

say "-- 阶段 3：新 VM 启动（镜像全新构建，挂回同一组卷）"
docker compose up -d --build >> "$EV" 2>&1
for i in $(seq 1 40); do curl -s -m 3 http://localhost:18088/health > /dev/null && break; sleep 2; done
for i in $(seq 1 40); do [ "$(PSQL 'SELECT 1')" = "1" ] && break; sleep 2; done
say "新 VM 就绪（edge + postgres 均应答）"

say "-- 阶段 4：等编排层自动续跑完成"
wait $ORCH
say "orchestrator 退出码: $?"
sleep 2

say "-- 阶段 5：断言"
FAIL=0
for i in $(seq -w 1 $STEPS); do
  P="$TAG-$i"
  C=$(curl -s -m 5 -H "X-Main-Agent-Token: $MAIN_TOK" http://localhost:18088/inbox | python3 -c "
import json, sys
d = json.load(sys.stdin)['inbox']
print(sum(1 for m in d if m.get('payload') == '$P'))")
  [ "$C" = "1" ] || { say "FAIL $P 出现 $C 次"; FAIL=1; }
done
[ $FAIL = 0 ] && say "PASS $STEPS 条消息每条恰好一次（恢复时先核对信箱，在途步骤没重发）"
PGM=$(PSQL "SELECT count(*) FROM messages WHERE payload LIKE '$TAG-%'")
say "postgres 送达记录（拆机前写入 $RECORDED 行）重建后读回: $PGM 行"
[ "$PGM" = "$RECORDED" ] && say "PASS postgres 系统状态存活" || say "FAIL postgres 记录数不符"
HOME_OK=$(docker exec hatch-runtime cat /home/m7-keepsake.txt 2>/dev/null)
[ -n "$HOME_OK" ] && say "PASS 家目录文件存活: $HOME_OK" || say "FAIL 家目录文件丢失"
if docker exec hatch-runtime ls /m7-scratch.txt > /dev/null 2>&1; then
  say "FAIL 容器层临时文件居然还在"
else
  say "PASS 容器层临时文件已随旧 VM 消失（黄金镜像 + overlay 用完就丢）"
fi
AUTH_AFTER=$(curl -s -m 8 http://localhost:18081/admin/entries -H "X-Admin-Token: $TOK" | python3 -c "import json,sys; print(len(json.load(sys.stdin).get('entries', [])))")
[ "$AUTH_AFTER" = "$AUTH_BEFORE" ] && say "PASS 安全盒条目数不变: $AUTH_AFTER" || say "FAIL 安全盒条目数 $AUTH_BEFORE -> $AUTH_AFTER"
say "=== M7 演练结束 ==="
