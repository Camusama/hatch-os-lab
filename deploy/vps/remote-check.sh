#!/bin/bash
# 在 VPS 的部署目录里运行：逐项健康检查。每项都走真实接口，不只看容器在不在。
# 刚启动的服务最多等 60 秒。有任何一项不过就非零退出。
cd "$(dirname "$0")/../.." || exit 1
val() { sed -n "s/^$1='\(.*\)'\$/\1/p" .env; }
MT=$(val MAIN_AGENT_TOKEN); HT=$(val HOME_API_TOKEN); VT=$(val VAULT_ADMIN_TOKEN)
bad=0; END=$((SECONDS + 60))
ck() { # ck <名字> <说明> <命令...>
  local n=$1 d=$2; shift 2
  while ! out=$("$@" 2>&1); do
    [ $SECONDS -ge $END ] && { printf '不过  %-12s %s\n      %s\n' "$n" "$d" "$(tail -c 300 <<<"$out")"; bad=$((bad+1)); return; }
    sleep 2
  done
  printf '通过  %-12s %s\n' "$n" "$d"
}
get() { curl -fsS -m 8 "$@"; }
insent() { docker exec hatch-sentinel python3 -c "import urllib.request as u; print(u.urlopen('$1',timeout=5).read().decode()[:2000])"; }
sbx() { get -X POST -H "X-Main-Agent-Token: $MT" -H 'Content-Type: application/json' -d "{\"cmd\":\"$1\",\"timeout\":20}" http://127.0.0.1:18088/sandbox/exec; }
asleep() { [ "$(docker inspect -f '{{.State.Status}}' "$1" 2>/dev/null)" = exited ]; }

pg_ok()      { docker exec hatch-sentinel python3 -c "import os,psycopg; print(psycopg.connect(os.environ['SENTINEL_PG_DSN'],connect_timeout=5).execute('select count(*) from grants').fetchone())"; }
sentinel_ok(){ insent http://127.0.0.1:8002/policy | grep -q '"source": "pg"' || { echo "策略不是从库里读的"; return 1; }; }
authd_ok()   { insent http://authd:8001/health && get -H "X-Admin-Token: $VT" http://127.0.0.1:18081/admin/entries; }
runtime_ok() { docker exec hatch-runtime sh -c 'grep -q " /home nfs4 " /proc/mounts' || { echo "/home 没有挂上 NFS"; return 1; }; insent http://runtime-cell:8004/health; }
nfs_ok()     { local f=".vps-check-$$"; docker exec hatch-runtime sh -c "echo ok > /home/$f" && get -H "X-Home-Token: $HT" "http://127.0.0.1:18083/read?path=$f" | grep -q ok; local r=$?; docker exec hatch-runtime rm -f "/home/$f"; return $r; }
sandbox_ok() { sbx 'echo $((6*7))' | grep -q 42; }
egress_ok()  { docker exec hatch-sandbox python3 -c "import urllib.request as u; u.urlopen('https://pypi.org/simple/pip/',timeout=10).read(1)"; }
deny_ok()    { ! docker exec hatch-sandbox python3 -c "import urllib.request as u; u.urlopen('https://example.com/',timeout=8)" 2>/dev/null || { echo "白名单外的站点居然通了"; return 1; }; }
noport_ok()  { ! ss -Hltn | awk '{print $4}' | grep -E ':(18081|18082|18083|18084|18088|18432)$' | grep -v '^127\.0\.0\.1:' || { echo "有端口没绑在回环上"; return 1; }; }

ck postgres   "库可读（$( [ -n "$(val COMPOSE_PROFILES)" ] && echo 自带 || echo 托管 )）" pg_ok
ck authd      "使用面与写入面（口令有效）" authd_ok
ck sentinel   "策略来自库" sentinel_ok
ck loginagent "/health" get http://127.0.0.1:18082/health
ck fileserver "家目录 API（$(val HOME_BACKEND)）" get -H "X-Home-Token: $HT" "http://127.0.0.1:18083/list?path="
ck fileserver "沙箱的文件 API" get -H "X-Home-Token: $HT" "http://127.0.0.1:18084/list?path="
ck runtime    "/home 是 NFS 挂载、本体在答" runtime_ok
ck nfs        "runtime 写的文件，fileserver 读得到" nfs_ok
ck hostsvc    "推理桩端口" docker exec hatch-sentinel python3 -c "import socket; socket.create_connection(('hostsvc',8003),5)"
ck edge       "/health" get http://127.0.0.1:18088/health
for p in bob alice; do
  if asleep hatch-peer-$p; then echo "休眠  peer-$p       由编排层按需唤醒"; else ck peer-$p "经 edge 可达" get -H "X-Main-Agent-Token: $MT" http://127.0.0.1:18088/received-$p; fi
done
if asleep hatch-sandbox; then echo "休眠  sandbox      由编排层按需唤醒"; else
  ck sandbox  "经 edge→sentinel 真执行" sandbox_ok
  ck egress   "白名单内站点可出网" egress_ok
  ck egress-deny "白名单外站点被拦" deny_ok
fi
ck ports      "所有端口只绑回环" noport_ok
[ $bad = 0 ] || { echo "$bad 项不过"; exit 1; }
