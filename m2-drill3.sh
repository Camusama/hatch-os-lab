#!/bin/bash
# M2 决定性版：先拆 VM，再启动 orchestrator。
# 它第一步就会撞上故障、进入等待；10 秒后重建 VM，它应自动续跑并一次做完。
# （前两版教训：orchestrator 每步约 9ms，优雅停机追不上它，杀不到在途步骤；
#  先拆后启是确定性的，不靠抢时序。）
cd ~/hatch-os-lab || exit 1
export PATH=/opt/homebrew/bin:$PATH
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
MAIN_TOK=$(sed -n 's/^MAIN_AGENT_TOKEN=//p' .env)   # 读收件箱要主 agent 口令
EV=/tmp/m2-evidence3.log
: > "$EV"
say() { echo "[$(date +%T)] $*" >> "$EV"; }

say "先拆 VM"
docker compose down >> "$EV" 2>&1
say "VM 已拆，启动 orchestrator（任务：三条 M2定版消息）"
python3 teaching-orchestrator/orchestrator.py "让 Bob 说：M2定版一；让 Bob 说：M2定版二；让 Bob 说：M2定版三" > /tmp/m2d-orch.log 2>&1 &
ORCH=$!
sleep 10
say "orchestrator 已等待约 10 秒，重建 VM"
docker compose up -d >> "$EV" 2>&1
wait $ORCH
say "orchestrator 退出码: $?"
say "等待行数: $(grep -c '等待' /tmp/m2d-orch.log)"
grep '等待' /tmp/m2d-orch.log | head -2 >> "$EV"
sleep 3
for p in M2定版一 M2定版二 M2定版三; do
  n=$(curl -s -H "X-Main-Agent-Token: $MAIN_TOK" http://localhost:18088/inbox | python3 -c "import json,sys
d = json.load(sys.stdin)['inbox']
print(sum(1 for m in d if m['payload'] == sys.argv[1]))" "$p")
  say "计数 $p: $n"
done
python3 teaching-orchestrator/orchestrator.py --status >> "$EV" 2>&1
say "演练结束"
