#!/bin/bash
# 安全盒 v2 验收：逐条验证“只许用，不许读”
# 用法：docker compose up -d --build 之后，执行 bash examples/isolation/vault.sh
# 每次运行会新增一条假登录并在最后删除它；任一项不符，退出码非 0
set -uo pipefail
cd "$(dirname "$0")/../.."
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"

# 口令只在根 .env 里（tools/gen_secrets.sh 生成）
export VAULT_ADMIN_TOKEN="${VAULT_ADMIN_TOKEN:-$(sed -n 's/^VAULT_ADMIN_TOKEN=//p' .env)}"
ORIGIN="https://www.bestbuy.com"
USERNAME="marcus.fake88@example.com"
PASSWORD="Fake-$(python3 -c 'import secrets; print(secrets.token_hex(12))')"   # 每次随机的假密码
FAILED=0

check() {  # check 说明 实际输出 期望包含的文本
  if [[ "$2" == *"$3"* ]]; then echo "  通过：$1"
  else echo "  失败：$1（期望含「$3」，实际：$2）"; FAILED=1; fi
}

# 从某个容器里发 HTTP 请求：post 容器 URL JSON（只在 loginagent 里才有登录代理令牌）
post() {
  docker compose exec -T "$1" python3 -c '
import os, sys, urllib.error, urllib.request
req = urllib.request.Request(sys.argv[1], data=sys.argv[2].encode(), headers={
    "Content-Type": "application/json",
    "X-Login-Agent-Token": os.environ.get("LOGIN_AGENT_TOKEN", "")})
try:
    print(urllib.request.urlopen(req, timeout=10).read().decode())
except urllib.error.HTTPError as e:
    print(e.code, e.read().decode())
' "$2" "$3"
}
field() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }

echo "== 1. 用户在客户端直写一条 bestbuy.com 的假登录"
ID=$(printf '%s\n' "$PASSWORD" | python3 tools/vault_admin.py add \
  --label bestbuy.com --username "$USERNAME" --origin "$ORIGIN")
if [[ ! "$ID" =~ ^[0-9a-f-]{36}$ ]]; then echo "  失败：没有拿到条目 id，后面无法继续"; exit 1; fi
echo "  通过：只拿回条目 id $ID"

echo "== 2. GET /entries 只见标签和打码账号"
LIST=$(docker compose exec -T runtime-cell python3 -c '
import urllib.request
print(urllib.request.urlopen("http://authd:8001/entries", timeout=10).read().decode())')
VERDICT=$(printf '%s' "$LIST" | ID="$ID" USERNAME="$USERNAME" PASSWORD="$PASSWORD" python3 -c '
import json, os, sys
raw = sys.stdin.read()
entries = json.loads(raw)["entries"]
mine = next(e for e in entries if e["id"] == os.environ["ID"])
print("  看到的条目：", mine["label"], mine["username_hint"], file=sys.stderr)
allowed = {"id", "kind", "label", "username_hint", "bound_origin", "status", "created_at"}
ok = all(set(e) == allowed for e in entries)
ok = ok and mine["label"] == "bestbuy.com" and mine["username_hint"] == "m***88@e***.com"
ok = ok and os.environ["USERNAME"] not in raw and os.environ["PASSWORD"] not in raw
print("clean" if ok else "leak")')
check "没有密文字段、完整账号或密码" "$VERDICT" "clean"

echo "== 3. 错误 origin 申请使用"
for BAD in https://www.bestbuy.com.evil.example https://bestbuy.com http://www.bestbuy.com; do
  check "$BAD 被拒" \
    "$(post runtime-cell http://authd:8001/request-use "{\"entry_id\":\"$ID\",\"origin\":\"$BAD\",\"op\":\"fill_login\"}")" \
    "denied_origin_mismatch"
done

echo "== 4. 正确 origin，runtime 经登录代理填充"
FILL=$(post runtime-cell http://loginagent:8008/fill "{\"entry_id\":\"$ID\",\"origin\":\"$ORIGIN\"}")
echo "  runtime 收到的全部内容：$FILL"
check "填充成功" "$FILL" '"filled": true'
if [[ "$FILL" == *"$PASSWORD"* || "$FILL" == *"$USERNAME"* ]]; then echo "  失败：响应里有明文"; FAILED=1; fi

echo "== 5. 令牌只能兑换一次，且只能由登录代理兑换"
USE="{\"entry_id\":\"$ID\",\"origin\":\"$ORIGIN\",\"op\":\"fill_login\"}"
redeem_body() { printf '{"use_token":"%s","session":"%s"}' "$(field use_token <<<"$1")" "$(field session <<<"$1")"; }
BODY=$(redeem_body "$(post runtime-cell http://authd:8001/request-use "$USE")")
FIRST=$(post loginagent http://authd:8001/redeem "$BODY")
if [[ "$FIRST" == *"$PASSWORD"* ]]; then echo "  通过：第一次兑换拿到的正是存进去的密码（此处不打印）"
else echo "  失败：第一次兑换没有得到正确的值"; FAILED=1; fi
check "第二次兑换被拒" "$(post loginagent http://authd:8001/redeem "$BODY")" "denied_token"
BODY=$(redeem_body "$(post runtime-cell http://authd:8001/request-use "$USE")")
check "runtime 自己拿令牌去兑换被拒" "$(post runtime-cell http://authd:8001/redeem "$BODY")" "denied_caller"

echo "== 6. 删除后立即失效"
BODY=$(redeem_body "$(post runtime-cell http://authd:8001/request-use "$USE")")   # 删除前就发出去的令牌
check "删除" "$(python3 tools/vault_admin.py delete "$ID")" '"deleted": true'
check "列表里不再有这一条" "$(python3 tools/vault_admin.py list | grep -cF "$ID")" "0"
check "删除后再申请被拒" "$(post runtime-cell http://authd:8001/request-use "$USE")" "denied_policy"
check "删除后经登录代理也被拒" \
  "$(post runtime-cell http://loginagent:8008/fill "{\"entry_id\":\"$ID\",\"origin\":\"$ORIGIN\"}")" "denied_policy"
check "删除前发出的令牌也作废" "$(post loginagent http://authd:8001/redeem "$BODY")" "denied_revoked"

run_regression() {
  echo "== 8. 回归：network.sh 六个实验 + agent.py 五步"
  local out agent
  out=$(bash examples/isolation/network.sh 2>&1); printf '%s\n' "$out" | sed 's/^/  | /'
  # 实验 1/2/3/4/6 各打印一次“结果：…（符合预期）”；实验 5 看真实的拒绝响应
  check "实验 1/2/3/4/6 全部符合预期" "$(grep -c '结果：.*符合预期' <<<"$out")" "5"
  check "实验 5 篡改被拒" "$out" "approval hash does not match payload"
  if grep -q '失效！' <<<"$out"; then echo "  失败：network.sh 报告了隔离失效"; FAILED=1; fi
  if agent=$(python3 examples/teaching-orchestrator/agent.py 2>&1); then echo "  通过：agent.py 退出码 0"
  else echo "  失败：agent.py 退出码非 0"; FAILED=1; fi
  printf '%s\n' "$agent" | cut -c1-200 | sed 's/^/  | /'
  check "第 1 步推理" "$agent" "[模拟推理] 关于「什么是 cell？」"
  check "第 2 步问 Bob" "$agent" "[模拟推理] 关于「介绍一下你自己」"
  check "第 3 步带证明投递（/sign）" "$agent" "delivered-with-valid-proof"
  check "第 4 步敏感内容扣下" "$agent" "'decision': 'held'"
  check "第 5 步收件箱验签落盘（/verify）" "$agent" "'proof_ok': True"
}
# 先跑回归再搜明文，这样第 7 项能覆盖整个流程产生的日志
run_regression

echo "== 7. 在日志、卷文件、审计里搜假密码明文"
# 搜索词经标准输入传进容器，不出现在参数里。grep：0=命中 1=没命中 其他=搜索本身出错
expect_zero() { case "$2" in 1) echo "  通过：$1 零命中" ;; 0) echo "  失败：$1 里有明文！"; FAILED=1 ;;
  *) echo "  失败：$1 搜索出错（grep 退出码 $2）"; FAILED=1 ;; esac; }
in_volume() { printf '%s\n' "$1" | docker compose exec -T "$2" grep -rlF -f /dev/stdin "$3"; }

LOGS=$(mktemp); trap 'rm -f "$LOGS"' EXIT
docker compose logs --no-color >"$LOGS" 2>&1 || { echo "  失败：取不到容器日志"; FAILED=1; }
check "对照：日志确实取到了（含 authd 启动行）" "$(cat "$LOGS")" "authd v2 up"
check "对照：同样的搜法能在卷里搜到标签" "$(in_volume bestbuy.com authd /secrets)" "entries.json"
for WHAT in "假密码:$PASSWORD" "完整账号:$USERNAME"; do
  NAME="${WHAT%%:*}"; VALUE="${WHAT#*:}"
  grep -qF -f <(printf '%s\n' "$VALUE") "$LOGS"; expect_zero "全部容器日志（$NAME）" $?
  in_volume "$VALUE" authd /secrets; expect_zero "authd 卷，含 entries.json 和 audit.log（$NAME）" $?
  in_volume "$VALUE" runtime-cell /home; expect_zero "runtime 家目录（$NAME）" $?
  in_volume "$VALUE" sentinel /state; expect_zero "sentinel 审计（$NAME）" $?
done
AUDIT=$(python3 tools/vault_admin.py audit)
grep -F "$ID" <<<"$AUDIT" | sed 's/^/  | /'
check "审计哈希链" "$AUDIT" "哈希链： 完整"
for EVENT in entry_created use_requested use_redeemed use_denied entry_deleted; do
  check "审计里有 $EVENT" "$(grep -F "$ID" <<<"$AUDIT")" "\"event\": \"$EVENT\""
done

if [[ $FAILED == 0 ]]; then echo "全部验收通过。"; else echo "有验收项失败，见上。"; fi
exit $FAILED
