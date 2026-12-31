#!/bin/bash
# 负面对照实验：在 peer-bob 容器里逐项验证“没有路”这件事
# 用法：docker compose up -d 之后执行 bash examples/isolation/network.sh
set -u
cd "$(dirname "$0")/../.."
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"
PEER="docker compose exec -T peer-bob python3 -c"

echo "== 实验 1：peer 想直连 authd 偷密钥（网络层根本没有这条路）"
$PEER "
import urllib.request
try:
    urllib.request.urlopen('http://authd:8001/info', timeout=4)
    print('  结果：连上了 —— 隔离失效！')
except Exception as e:
    print('  结果：连不上（符合预期）：', type(e).__name__)
"

echo "== 实验 2：peer 想直连 host services 用推理（只对 sentinel 开门）"
$PEER "
import urllib.request
try:
    urllib.request.urlopen('http://hostsvc:8003/', timeout=4)
    print('  结果：连上了 —— 隔离失效！')
except Exception as e:
    print('  结果：连不上（符合预期）：', type(e).__name__)
"

echo "== 实验 3：peer 想直连 runtime cell（只能经 sentinel 提议）"
$PEER "
import urllib.request
try:
    urllib.request.urlopen('http://runtime-cell:8004/health', timeout=4)
    print('  结果：连上了 —— 隔离失效！')
except Exception as e:
    print('  结果：连不上（符合预期）：', type(e).__name__)
"

echo "== 实验 4：peer 经 sentinel 越权（请求体自报主 agent 也没用，sentinel 只认口令）"
$PEER "
import json, os, urllib.request
req = urllib.request.Request('http://sentinel:8002/call',
    data=json.dumps({'caller':'main-agent','action':'safety','payload':{}}).encode(),
    headers={'Content-Type':'application/json', 'X-Caller-Token':os.environ['SENTINEL_TOKEN']})
try:
    urllib.request.urlopen(req, timeout=5)
    print('  结果：放行了 —— 策略失效！')
except urllib.error.HTTPError as e:
    body = e.read().decode()
    ok = 'scope violation: bob' in body   # 按 bob 算，不是按自报的主 agent 算
    print('  结果：被拒，HTTP', e.code, '（符合预期）' if ok else '理由不对：' + body)
"

echo "== 实验 5：peer 篡改已审批的内容再发送（哈希绑定）"
MAIN_TOK=$(sed -n 's/^MAIN_AGENT_TOKEN=//p' .env)   # 这两条路由只认主 agent 口令
HASH=$(curl -s -X POST localhost:18088/propose-bob -H "X-Main-Agent-Token: $MAIN_TOK" -H 'Content-Type: application/json' -d '{"payload":"原消息"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["hash"])')
curl -s -X POST localhost:18088/send-bob -H "X-Main-Agent-Token: $MAIN_TOK" -H 'Content-Type: application/json' -d "{\"payload\":\"被改过的消息\",\"approval_hash\":\"$HASH\"}"
echo "  <- 上面应为哈希不符的拒绝（符合预期）"

echo "== 实验 6：authd 有没有“读出密钥”的接口"
curl -s http://localhost:18088/health >/dev/null
docker compose exec -T runtime-cell python3 -c "
import urllib.request
try:
    urllib.request.urlopen('http://authd:8001/secret', timeout=4)
    print('  结果：拿到了 —— 设计失效！')
except Exception as e:
    print('  结果：没有这个接口（符合预期）：', e)
"

echo "== 审计日志（sentinel 记录的每一次请求与裁决）"
docker compose exec -T sentinel python3 -c "
import json, os, urllib.request
d = json.loads(urllib.request.urlopen(urllib.request.Request('http://localhost:8002/audit',
    headers={'X-Caller-Token': os.environ['SENTINEL_TOKEN_EDGE']})).read())
for row in d['audit']: print('  ', row)
"
echo "全部实验结束。"
