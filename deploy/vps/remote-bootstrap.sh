#!/bin/bash
# 在 VPS 上以 root 运行：装前置、加载内核模块。可重复执行，已有的不动。
# 用法：remote-bootstrap.sh <部署用户> <部署目录> <local|livedisk>
set -euo pipefail
WHO=$1; DIR=$2; HOME_BACKEND=$3
say() { echo "[bootstrap] $*"; }
. /etc/os-release
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
apt_() { apt-get -o DPkg::Lock::Timeout=300 -qq "$@" >/dev/null; }

if docker compose version >/dev/null 2>&1; then
  say "Docker 已有：$(docker --version)"
else
  case "$ID" in ubuntu|debian) ;; *) echo "只支持 Ubuntu/Debian，当前是 $ID；请先自行装好 Docker 与 compose 插件再重跑" >&2; exit 1 ;; esac
  say "装 Docker（官方 apt 源）"
  apt_ update; apt_ install -y ca-certificates curl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID $VERSION_CODENAME stable" >/etc/apt/sources.list.d/docker.list
  # 只在本脚本装 Docker 时写：别改别人已有的 daemon 配置
  mkdir -p /etc/docker
  [ -e /etc/docker/daemon.json ] || echo '{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}' >/etc/docker/daemon.json
  apt_ update; apt_ install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker >/dev/null 2>&1
v=$(docker compose version --short); v=${v#v}
[ "$(printf '2.24.4\n%s\n' "$v" | sort -V | head -1)" = 2.24.4 ] || { echo "compose $v 太旧，要 2.24.4 以上（!override 语法）" >&2; exit 1; }
[ "$WHO" = root ] || usermod -aG docker "$WHO"

mods="nfs nfsv4"; [ "$HOME_BACKEND" = livedisk ] && mods="$mods nbd"
for m in $mods; do
  modprobe "$m" 2>/dev/null && continue
  [ "$ID" = ubuntu ] && { say "缺内核模块 $m，装 linux-modules-extra"; apt_ update; apt_ install -y "linux-modules-extra-$(uname -r)"; }
  modprobe "$m" || { echo "内核 $(uname -r) 没有模块 $m（精简版云内核常见），换标准内核后重跑" >&2; exit 1; }
done
printf '%s\n' $mods >/etc/modules-load.d/hatch.conf

# 编译活盘插件和装沙箱依赖会冲高内存；小机器没有 swap 时补 2G
if [ "$(awk '/MemTotal/{print $2}' /proc/meminfo)" -lt 4000000 ] && [ -z "$(swapon --noheadings --show)" ] && [ ! -e /swapfile ]; then
  say "内存不足 4G 且无 swap，建 2G /swapfile"
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi
install -d -o "$WHO" -g "$(id -gn "$WHO")" "$DIR"
say "就绪：$PRETTY_NAME $(uname -m)，$(docker --version)，compose $v，模块 $mods"
