#!/bin/bash
# M2 复验（脱离 SSH 时序版）：全程在 Mac 本地以 nohup 跑，证据写 /tmp/m2-evidence.log。
# 任务 6 步；第 2 条落地后立刻 down，停 20 秒再 up——停机窗口远大于步间间隔，
# 后续步骤必然撞上故障、必须走 orchestrator 的等待/重试路径。
cd ~/hatch-os-lab || exit 1
export PATH=/opt/homebrew/bin:$PATH
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
MAIN_TOK=$(sed -n 's/^MAIN_AGENT_TOKEN=//p' .env)   # 读收件箱要主 agent 口令
EV=/tmp/m2-evidence.log
: > "$EV"
say() { echo "[$(date +%T)] $*" >> "$EV"; }

cnt() {
  curl -s --max-time 3 -H "X-Main-Agent-Token: $MAIN_TOK" http://localhost:18088/inbox 2>/dev/null \
    | python3 -c "import json,sys
try:
    d = json.load(sys.stdin)['inbox']
except Exception:
    d = []
print(sum(1 for m in d if m['payload'] == sys.argv[1]))" "$1" 2>/dev/null || echo 0
}

say "演练开始"
python3 teaching-orchestrator/orchestrator.py "让 Bob 说：M2复验二一；让 Bob 说：M2复验二二；让 Bob 说：M2复验二三；让 Bob 说：M2复验二四；让 Bob 说：M2复验二五；让 Bob 说：M2复验二六" > /tmp/m2c-orch.log 2>&1 &
ORCH=$!
for i in $(seq 1 90); do
  [ "$(cnt 'M2复验二二')" = "1" ] && break
  sleep 0.4
done
say "第二条已落地，docker compose down 拆 VM"
docker compose down >> "$EV" 2>&1
say "VM 已拆完，停 20 秒"
sleep 20
say "docker compose up -d 重建 VM"
docker compose up -d >> "$EV" 2>&1
say "VM 已重建，等 orchestrator 收尾"
wait $ORCH
say "orchestrator 退出码: $?"
say "等待行数（撞上故障的证据）: $(grep -c '等待' /tmp/m2c-orch.log)"
grep '等待' /tmp/m2c-orch.log | head -3 >> "$EV"
for p in M2复验二一 M2复验二二 M2复验二三 M2复验二四 M2复验二五 M2复验二六; do
  say "计数 $p: $(cnt "$p")"
done
python3 teaching-orchestrator/orchestrator.py --status >> "$EV" 2>&1
say "演练结束"
