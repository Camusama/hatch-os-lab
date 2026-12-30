#!/bin/bash
# 根 .env 里缺的口令随机补上（已有的不动），值从不打印。docker compose 缺任何一个都拒绝启动。
#   tools/gen_secrets.sh            补缺
#   tools/gen_secrets.sh --rotate VAULT_ADMIN_TOKEN …   换新指定的几个
#   tools/gen_secrets.sh --names    只列名字
# VAULT_ADMIN_TOKEN 和 MAIN_AGENT_TOKEN、HOME_API_TOKEN 另有本机进程在用：换新时脚本会把
# agent-backend/.env、agent-chat-ui/.env.local 里已有的同名行一起改掉；改完要重建容器、重启进程。
set -euo pipefail
NAMES="MAIN_AGENT_TOKEN HOME_API_TOKEN LOGIN_AGENT_TOKEN VAULT_ADMIN_TOKEN SENTINEL_TOKEN_EDGE SENTINEL_TOKEN_RUNTIME SENTINEL_TOKEN_BOB SENTINEL_TOKEN_ALICE SENTINEL_TOKEN_CAROL EDGE_DELIVER_TOKEN"
[ "${1:-}" != --names ] || { echo "$NAMES"; exit 0; }
cd "$(dirname "$0")/.."
umask 077; touch .env
has() { grep -q "^$1=." "$2" 2>/dev/null; }
put() { # put <名字> <文件>：值从标准输入来，不上命令行
  local v; IFS= read -r v
  awk -v k="$1" 'index($0, k "=") != 1' "$2" >"$2.gen-tmp"
  printf '%s=%s\n' "$1" "$v" >>"$2.gen-tmp"
  cat "$2.gen-tmp" >"$2"; rm -f "$2.gen-tmp"
}
rotate=""; [ "${1:-}" != --rotate ] || { shift; rotate="$*"; }
for k in $NAMES; do
  if has "$k" .env && [[ " $rotate " != *" $k "* ]]; then continue; fi
  new=$(openssl rand -hex 24)
  put "$k" .env <<<"$new"
  for f in agent-backend/.env agent-chat-ui/.env.local; do if has "$k" "$f"; then put "$k" "$f" <<<"$new"; fi; done
  echo "已生成 $k"
done
