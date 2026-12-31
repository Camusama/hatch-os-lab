#!/bin/bash
# 编排层「4 个 Pod」的本机形态：4 个 LangGraph 副本 + Caddy 轮询 LB。
# 副本无状态（checkpoint 在 DATABASE_URL 指向的托管 PG 里），杀掉任意
# 一个，其余副本能续跑它的线。用 法：bash cluster/run-cluster.sh [stop]
cd "$(dirname "$0")/.." || exit 1
export PATH=/opt/homebrew/bin:$HOME/.local/bin:$PATH
# hatch 栈的 docker 一律指向专用 VM ~/.colima-hatch（双保险：integrations/hatchos/docker_cli.py 里也有同一默认值）。
# 不改系统默认 docker context——那是 homelab 的日常指向。
export DOCKER_HOST="${DOCKER_HOST:-unix://$HOME/.colima-hatch/default/docker.sock}"

# 每个副本同时能跑几个 run。不写明时实测只有 1（日志 Worker stats 的 max=1）：
# 派出去的子对话占着唯一的名额，主对话的新消息只能排队等它们跑完。
JOBS="${AGENT_JOBS_PER_WORKER:-10}"

if [ "$1" = "stop" ]; then
  pkill -f "caddy run --config cluster/Caddyfile" 2>/dev/null
  for p in 2124 2125 2126 2127; do
    pid=$(lsof -ti tcp:$p 2>/dev/null)
    [ -n "$pid" ] && kill $pid 2>/dev/null
  done
  # 必须等端口真正释放再返回：stop 后立刻 start 时，旧进程还占着
  # 2124 的话，新副本会静默换到随机端口、集群少一个副本
  # （2026-12-26 批次 3 实测）。等满 30 秒还不放就强杀。
  for i in $(seq 1 30); do
    busy=0
    for p in 2124 2125 2126 2127; do
      [ -n "$(lsof -ti tcp:$p 2>/dev/null)" ] && busy=1
    done
    [ "$busy" = "0" ] && break
    if [ "$i" = "15" ]; then
      for p in 2124 2125 2126 2127; do
        pid=$(lsof -ti tcp:$p 2>/dev/null)
        [ -n "$pid" ] && kill -9 $pid 2>/dev/null
      done
    fi
    sleep 1
  done
  echo "cluster stopped"
  exit 0
fi

# 建表只在这里（db/migrate.py）；服务自己只核对版本，落后就不启动
.venv/bin/python ../db/migrate.py || { echo "迁移没成功，不启动" >&2; exit 1; }

# 必须先起第一个副本、等它把 PG 里的 checkpoint 迁移做完，其余副本再起：
# 四个一起起会同时写 checkpoint_migrations，三个会撞唯一键当场退出
# （2026-12-25 实测）。迁移落完之后 setup 是幂等的，谁先谁后无所谓。
nohup .venv/bin/langgraph dev --port 2124 --host 127.0.0.1 --no-browser --n-jobs-per-worker "$JOBS" \
  > /tmp/langgraph-rep0.log 2>&1 &
echo "replica 0 on :2124 pid $!"
for i in $(seq 1 40); do curl -s -m 3 http://localhost:2124/ok > /dev/null && break; sleep 2; done
for i in 1 2 3; do
  port=$((2124 + i))
  nohup .venv/bin/langgraph dev --port $port --host 127.0.0.1 --no-browser --n-jobs-per-worker "$JOBS" \
    > /tmp/langgraph-rep$i.log 2>&1 &
  echo "replica $i on :$port pid $!"
done
for i in 1 2 3; do
  for t in $(seq 1 40); do curl -s -m 3 http://localhost:$((2124 + i))/ok > /dev/null && break; sleep 1; done
done
# 防呆：:2024 若被非 caddy 的进程占着（旧单实例残留），先清掉再起 caddy
for pid in $(lsof -tiTCP:2024 -sTCP:LISTEN 2>/dev/null); do
  case "$(ps -o command= -p "$pid")" in
    *caddy*) ;;
    *) kill "$pid" 2>/dev/null && echo "killed squatter on :2024 (pid $pid)" ;;
  esac
done
nohup caddy run --config cluster/Caddyfile > /tmp/caddy-cluster.log 2>&1 &
echo "LB (caddy) on :2024 pid $!"
sleep 2
curl -s -m 5 http://localhost:2024/ok && echo " <- LB /ok"
