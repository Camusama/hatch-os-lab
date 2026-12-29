#!/bin/bash
# M2 演练：任务进行中把整套“VM”拆掉重建，验证主 agent 靠账本续跑、不重复投递。
# 在 Mac 上本地跑（时序在本机内完成，不受 SSH 延迟影响）。
cd ~/hatch-os-lab || exit 1
export PATH=/opt/homebrew/bin:$PATH
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
MAIN_TOK=$(sed -n 's/^MAIN_AGENT_TOKEN=//p' .env)   # 读收件箱要主 agent 口令

count() {
  # 重建刚完成时 edge/runtime 可能瞬时 502，读到空表会误报 0，故重试几次取非零结果
  local n=0
  for _ in 1 2 3 4 5; do
    n=$(curl -s --max-time 3 -H "X-Main-Agent-Token: $MAIN_TOK" http://localhost:18088/inbox 2>/dev/null \
      | python3 -c "import json,sys
try:
    d = json.load(sys.stdin)['inbox']
except Exception:
    d = []
print(sum(1 for m in d if m['payload'] == sys.argv[1]))" "$1" 2>/dev/null || echo 0)
    [ "$n" != "0" ] && break
    sleep 2
  done
  echo "$n"
}

echo "基线：三条演练消息在收件箱的出现次数"
for p in M2演练第一条 M2演练第二条 M2演练第三条; do echo "  $p: $(count "$p")"; done

python3 teaching-orchestrator/orchestrator.py "问 Bob：介绍一下你自己；让 Bob 说：M2演练第一条；让 Bob 说：M2演练第二条；让 Bob 说：M2演练第三条" > /tmp/m2-orch.log 2>&1 &
ORCH=$!

for i in $(seq 1 80); do
  [ "$(count 'M2演练第一条')" = "1" ] && break
  sleep 0.5
done
echo "第一条已投递，任务进行中——现在拆 VM（docker compose down）"
docker compose down 2>&1 | tail -1
sleep 8
echo "重建 VM（docker compose up -d）"
docker compose up -d 2>&1 | tail -1

wait $ORCH
echo "orchestrator 退出码: $?"
echo "结果核对（每条应恰好出现 1 次）："
for p in M2演练第一条 M2演练第二条 M2演练第三条; do echo "  $p: $(count "$p")"; done
python3 teaching-orchestrator/orchestrator.py --status
