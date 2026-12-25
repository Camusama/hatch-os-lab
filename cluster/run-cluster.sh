#!/bin/bash
# 编排层「4 个 Pod」的本机形态：4 个 LangGraph 副本 + Caddy 轮询 LB。
# 副本无状态（checkpoint 在 DATABASE_URL 指向的托管 PG 里），杀掉任意
# 一个，其余副本能续跑它的线。用 法：bash cluster/run-cluster.sh [stop]
cd "$(dirname "$0")/.." || exit 1
export PATH=/opt/homebrew/bin:$HOME/.local/bin:$PATH

if [ "$1" = "stop" ]; then
  pkill -f "caddy run --config cluster/Caddyfile" 2>/dev/null
  for p in 2124 2125 2126 2127; do
    pid=$(lsof -ti tcp:$p 2>/dev/null)
    [ -n "$pid" ] && kill $pid 2>/dev/null
  done
  echo "cluster stopped"
  exit 0
fi

for i in 0 1 2 3; do
  port=$((2124 + i))
  nohup .venv/bin/langgraph dev --port $port --host 127.0.0.1 --no-browser \
    > /tmp/langgraph-rep$i.log 2>&1 &
  echo "replica $i on :$port pid $!"
done
sleep 6
nohup caddy run --config cluster/Caddyfile > /tmp/caddy-cluster.log 2>&1 &
echo "LB (caddy) on :2024 pid $!"
sleep 2
curl -s -m 5 http://localhost:2024/ok && echo " <- LB /ok"
