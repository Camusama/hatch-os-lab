#!/bin/bash
# 哈奇 OS 上 VPS 的唯一入口。本机（Mac）运行，可重复执行。说明见 docs/vps-deploy.md。
#
#   hatch-vps.sh deploy  <ssh 目标> [选项]   部署或更新，最后逐项体检并列端点
#   hatch-vps.sh check   <ssh 目标>          只体检
#   hatch-vps.sh tunnel  <ssh 目标> up|down|status    SSH 隧道：端口 + docker.sock
#   hatch-vps.sh consume <ssh 目标> on|off   让本机编排层改用 / 停用 VPS 上那套
#
# ssh 目标：root@1.2.3.4，或 ~/.ssh/config 里的别名（端口、私钥都写在那里）。
# 选项：--name N          本机状态目录名 ~/.hatch-vps/N（默认取自目标）
#       --ssh-config F    用另一份 ssh 配置（会记住）
#       --livedisk-create 首次使用某个活盘卷时建卷并格式化；卷已存在会报错，不会覆盖
#       --takeover        允许使用生产卷 home-prod（真迁移时才用，先停掉本机那套）
#       --backend-env F / --ui-env F   consume 要改的 env 文件（默认本仓库的两份）
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
DIR=/opt/hatch-os-lab
die() { echo "错误：$*" >&2; exit 1; }
say() { echo "[hatch-vps] $*"; }
usage() { sed -n '4,17p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

[ $# -ge 2 ] || usage
CMD=$1 TARGET=$2; shift 2
NAME="" SSHCFG="" CREATE="" TAKEOVER="" ACTION=""
BENV=$ROOT/agent-backend/.env UENV=$ROOT/agent-chat-ui/.env.local
while [ $# -gt 0 ]; do case $1 in
  --name) NAME=$2; shift 2 ;;
  --ssh-config) SSHCFG=$2; shift 2 ;;
  --livedisk-create) CREATE=1; shift ;;
  --takeover) TAKEOVER=1; shift ;;
  --backend-env) BENV=$2; shift 2 ;;
  --ui-env) UENV=$2; shift 2 ;;
  up|down|status|on|off) ACTION=$1; shift ;;
  *) die "不认识的参数 $1" ;;
esac; done
case $TARGET in -*) die "ssh 目标不能以 - 开头" ;; esac
[ -n "$NAME" ] || NAME=$(printf %s "${TARGET#*@}" | tr -c 'A-Za-z0-9._-' _)
S=$HOME/.hatch-vps/$NAME; mkdir -p "$S"; chmod 700 "$HOME/.hatch-vps" "$S"
SECRETS=$S/secrets.env STACK=$S/stack.env SOCK=$S/docker.sock CTL=$S/ssh.ctl
[ -z "$SSHCFG" ] || printf %s "$SSHCFG" >"$S/ssh-config-path"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=4)
[ ! -s "$S/ssh-config-path" ] || SSH+=(-F "$(cat "$S/ssh-config-path")")
# 不复用用户 ssh 配置里的 ControlMaster：旧连接的会话看不到刚加的 docker 组
r() { "${SSH[@]}" -o ControlMaster=no -o ControlPath=none "$TARGET" "$@"; }

val() { sed -n "s/^$1=//p" "$SECRETS" | tail -1; }
rnd() { openssl rand -hex 24; }

# 口令名单只有 tools/gen_secrets.sh 里那一份
TOKENS=$("$ROOT/tools/gen_secrets.sh" --names)
# 密钥文件：没有就建；口令和库密码空着就随机补上。值从不打印。
load_secrets() {
  if git -C "$ROOT" ls-files --error-unmatch "$SECRETS" >/dev/null 2>&1; then die "$SECRETS 被 git 跟踪了，拒绝使用"; fi
  if [ ! -e "$SECRETS" ]; then (umask 077; cp "$HERE/secrets.env.example" "$SECRETS"); chmod 600 "$SECRETS"; say "已新建 $SECRETS"; fi
  local k
  for k in $TOKENS POSTGRES_PASSWORD; do
    if [ -z "$(val $k)" ]; then
      (umask 077; grep -v "^$k=" "$SECRETS" >"$SECRETS.tmp"; echo "$k=$(rnd)" >>"$SECRETS.tmp"); mv "$SECRETS.tmp" "$SECRETS"
    fi
  done
  ! grep -q "'" <(grep -v '^#' "$SECRETS") || die "$SECRETS 的值里不能有单引号"
}

# 由密钥文件算出整套栈的 .env：VPS 上 compose 用它，本机 vps provider 也用它（同一份，保证两边解析一致）
render() {
  load_secrets
  HB=$(val HOME_BACKEND); HB=${HB:-local}
  case $HB in local) ;; livedisk)
    local k; for k in LIVEDISK_VOL R2_ENDPOINT R2_BUCKET R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY; do [ -n "$(val $k)" ] || die "livedisk 模式缺 $k"; done
    [ "$(val LIVEDISK_VOL)" != home-prod ] || [ -n "$TAKEOVER" ] || die "home-prod 是本机在用的生产卷。真要迁移：先停本机栈，再加 --takeover" ;;
  *) die "HOME_BACKEND 只能是 local 或 livedisk" ;; esac
  DSN=$(val LAB_PG_DSN) PROFILES=""
  [ -n "$DSN" ] || { PROFILES=offline-seed; DSN="postgresql://hatch:$(val POSTGRES_PASSWORD)@postgres:5432/hatch"; }
  (umask 077; {
    echo "COMPOSE_PROJECT_NAME='hatch-os-lab'"
    echo "COMPOSE_FILE='docker-compose.yml:docker-compose.override.yml:deploy/vps/compose.vps.yml:deploy/vps/compose.home-$HB.yml'"
    echo "COMPOSE_PROFILES='$PROFILES'"
    echo "HOME_BACKEND='$HB'"
    # VPS 上没有平台层，五个口直接给客户端用
    printf "%s\n" "EDGE_HOST_PORT='18088'" "AUTHD_HOST_PORT='18081'" "LOGINAGENT_HOST_PORT='18082'" "HOME_HOST_PORT='18083'" "SANDBOX_FILES_HOST_PORT='18084'"
    echo "LAB_PG_DSN='$DSN'"
    for k in $TOKENS POSTGRES_PASSWORD \
             LIVEDISK_VOL R2_ENDPOINT R2_BUCKET R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY HOME_R2_SNAPSHOT_HOURS; do
      echo "$k='$(val $k)'"; done
  } >"$STACK")
}

endpoints() { cat <<T
端点（VPS 上只绑 127.0.0.1；本机经隧道访问）
  服务                  VPS                本机
  edge                  127.0.0.1:18088    http://127.0.0.1:28088
  authd 写入面          127.0.0.1:18081    http://127.0.0.1:28081
  loginagent            127.0.0.1:18082    http://127.0.0.1:28082
  fileserver            127.0.0.1:18083    http://127.0.0.1:28083
  沙箱的文件            127.0.0.1:18084    http://127.0.0.1:28084
  postgres（自带库时）  127.0.0.1:18432    127.0.0.1:28432
  docker                /var/run/docker.sock   $SOCK
T
}

tunnel_ok() { "${SSH[@]}" -S "$CTL" -O check "$TARGET" >/dev/null 2>&1; }
tunnel() { case $1 in
  up)
    if tunnel_ok; then say "隧道已在"; return; fi
    rm -f "$SOCK" "$CTL"
    # 所有口走这一条连接；任何一个转发不成就整体失败，不留半条隧道
    "${SSH[@]}" -f -N -M -S "$CTL" -o ExitOnForwardFailure=yes -o StreamLocalBindMask=0177 \
      -L 127.0.0.1:28088:127.0.0.1:18088 -L 127.0.0.1:28081:127.0.0.1:18081 \
      -L 127.0.0.1:28082:127.0.0.1:18082 -L 127.0.0.1:28083:127.0.0.1:18083 -L 127.0.0.1:28084:127.0.0.1:18084 \
      -L 127.0.0.1:28432:127.0.0.1:18432 -L "$SOCK:/var/run/docker.sock" "$TARGET"
    DOCKER_HOST=unix://$SOCK docker version --format '{{.Server.Version}}' >/dev/null || die "docker 转发不通（部署用户要在 docker 组里，重连后才生效）"
    say "隧道已起" ;;
  down) "${SSH[@]}" -S "$CTL" -O exit "$TARGET" 2>/dev/null || true; rm -f "$SOCK"; say "隧道已停" ;;
  status) tunnel_ok && say "隧道在" || { say "隧道不在"; return 1; } ;;
  *) usage ;; esac; }

# env 文件末尾的带标记段：同名变量后写的生效，删掉这段就恢复原样
B0="# >>> hatch-vps consume >>>" B1="# <<< hatch-vps consume <<<"
strip() { awk -v a="$B0" -v b="$B1" '$0==a{s=1} !s{print} $0==b{s=0}' "$1"; }
block() { # block <文件>，内容从标准输入来；空输入 = 只删
  [ -f "$1" ] || { say "没有 $1，跳过"; cat >/dev/null; return 0; }
  local body; body=$(cat)
  (umask 077; { strip "$1"; [ -z "$body" ] || printf '%s\n%s\n%s\n' "$B0" "$body" "$B1"; } >"$1.hatch-tmp")
  cat "$1.hatch-tmp" >"$1"; rm -f "$1.hatch-tmp"; say "已改 $1"
}
consume() { case $1 in
  on)
    [ -s "$STACK" ] || die "还没有部署过 $NAME"
    tunnel up
    sval() { sed -n "s/^$1='\(.*\)'\$/\1/p" "$STACK"; }
    local db; db=$(sval LAB_PG_DSN); [ -z "$(sval COMPOSE_PROFILES)" ] || db=${db/@postgres:5432/@127.0.0.1:28432}
    block "$BENV" <<T
VM_BACKEND=vps
VPS_STACK_ENV=$STACK
DOCKER_HOST=unix://$SOCK
EDGE_URL=http://127.0.0.1:28088
HOME_API_URL=http://127.0.0.1:28083
SANDBOX_FILES_URL=http://127.0.0.1:28084
LOGINAGENT_URL=http://127.0.0.1:28082
MAIN_AGENT_TOKEN=$(sval MAIN_AGENT_TOKEN)
HOME_API_TOKEN=$(sval HOME_API_TOKEN)
DATABASE_URL=$db
T
    block "$UENV" <<T
VAULT_ADMIN_URL=http://127.0.0.1:28081
VAULT_ADMIN_TOKEN=$(sval VAULT_ADMIN_TOKEN)
T
    say "重启编排层后生效：agent-backend/cluster/run-cluster.sh stop && agent-backend/cluster/run-cluster.sh" ;;
  off) block "$BENV" </dev/null; block "$UENV" </dev/null; say "重启编排层后回到本机那套；隧道可用 tunnel down 关掉" ;;
  *) usage ;; esac; }

deploy() {
  render
  git -C "$ROOT" diff --quiet HEAD -- docker-compose.yml docker-compose.override.yml services livedisk/v1 deploy/vps db \
    || say "注意：有未提交的改动，部署的是已提交的 HEAD，不含它们"
  local rev; rev=$(git -C "$ROOT" rev-parse --short HEAD)
  say "目标 $TARGET，版本 $rev，库 $([ -n "$PROFILES" ] && echo 自带 || echo 托管)，家目录 $HB"
  local who; who=$(r id -un) || die "ssh 连不上 $TARGET"
  [ "$who" = root ] || r sudo -n true || die "$who 需要免密 sudo"
  local su=""; [ "$who" = root ] || su="sudo -n"
  r "$su bash -s -- $who $DIR $HB" <"$HERE/remote-bootstrap.sh"
  # 只传 git 里已提交的文件：本机未跟踪的东西（含一切密钥文件）不可能混进去
  git -C "$ROOT" archive HEAD docker-compose.yml docker-compose.override.yml services livedisk/v1 deploy/vps db \
    | r "cd $DIR && rm -rf services livedisk deploy agent-backend db docker-compose*.yml && tar xf - && echo $rev > REVISION"
  r "umask 077; cat > $DIR/.env" <"$STACK"
  # 新开的 ssh 会话才带上刚加的 docker 组
  r "${CREATE:+LIVEDISK_CREATE=1 }bash $DIR/deploy/vps/remote-up.sh"
  check
}
check() { say "体检"; r "bash $DIR/deploy/vps/remote-check.sh" || die "体检没过"; endpoints; }

case $CMD in
  deploy) deploy ;; check) check ;;
  tunnel) tunnel "${ACTION:-status}" ;; consume) consume "$ACTION" ;;
  *) usage ;;
esac
