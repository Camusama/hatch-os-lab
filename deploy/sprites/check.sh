#!/bin/bash
# 在 Sprites 机器里用 root 跑：各间在不在、隔离守没守住。有一项不过就非零退出。
cd "$(dirname "$0")/../.." || exit 1
val() { sed -n "s/^$1=//p" .env; }
bad=0
ck() { # ck <说明> <命令...>：等它最多 60 秒
  local what=$1 end=$((SECONDS + 60)) out; shift
  while ! out=$("$@" 2>&1); do
    [ $SECONDS -lt $end ] || { echo "不过  $what：$(tail -c 300 <<<"$out")"; bad=$((bad + 1)); return; }
    sleep 1
  done
  echo "过    $what"
}
no() { # no <说明> <沙箱里的命令>：必须失败。先由前面的 ck 保证沙箱本身能跑命令
  if docker exec hatch-sandbox bash -c "$2" >/dev/null 2>&1; then echo "不过  $1"; bad=$((bad + 1)); else echo "过    $1"; fi
}
edge() { curl -fsS -m 25 -H "X-Main-Agent-Token: $(val MAIN_AGENT_TOKEN)" -H 'Content-Type: application/json' "http://127.0.0.1:17088$1" "${@:2}"; }
run() { edge /sandbox/exec -d "{\"cmd\":\"$1\",\"timeout\":20}" | grep -q "$2"; }
all_up() { [ -z "$(docker compose ps -a --format '{{.Name}} {{.State}}' | grep -v 'hatch-tools exited' | grep -v ' running')" ]; }
policy() { docker exec hatch-sentinel python3 -c "import os,urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8002/policy',headers={'X-Caller-Token':os.environ['SENTINEL_TOKEN_EDGE']}),timeout=5).read().decode())" | grep -q '"source": "pg"'; }
vault() { curl -fsS -m 8 -H "X-Admin-Token: $(val VAULT_ADMIN_TOKEN)" http://127.0.0.1:17081/admin/entries; }
site() { echo "import urllib.request as u; u.urlopen('$1',timeout=10).read(1)"; }
ip_of() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$1" | awk '{print $1}'; }
reach() { echo "timeout 5 bash -c '</dev/tcp/$1/$2'"; }

ck "各间都在跑" all_up
ck "命令经入口、审批那一关，在沙箱里真跑" run 'expr 40 + 2' 42
ck "审批的规矩来自库" policy
ck "保险柜写入面（要口令）" vault
ck "审批那一关够得着保险柜（对照：下面沙箱够不着）" docker exec hatch-sentinel python3 -c "$(site http://authd:8001/health)"
ck "记忆索引在答" docker exec hatch-memory python3 -c "$(site http://127.0.0.1:8010/health)"
for p in bob alice; do ck "同伴 $p" edge /received-$p; done
ck "沙箱能去名单里的网站" docker exec hatch-sandbox python3 -c "$(site https://pypi.org/simple/pip/)"
no "沙箱去不了名单外的网站" "python3 -c \"$(site https://example.com/)\""
no "沙箱不能绕过出口门直连" "$(reach 1.1.1.1 443)"
no "沙箱连不上保险柜" "$(reach "$(ip_of hatch-authd)" 8001)"
no "沙箱连不上数据库" "$(reach "$(ip_of hatch-postgres)" 5432)"
no "沙箱连不上记忆索引" "$(reach "$(ip_of hatch-memory)" 8010)"
no "沙箱连不上读笔记的那间" "$(reach "$(ip_of hatch-notes)" 18083)"
no "沙箱看不到读笔记的凭证" "ls /opt/hatch-notes /lent"
no "沙箱连不上这台机器自己的接口" "$(reach 198.18.0.128 17081)"
no "沙箱看不到 Docker" "test -S /var/run/docker.sock"
[ $bad = 0 ] || { echo "$bad 项不过"; exit 1; }
