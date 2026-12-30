#!/bin/bash
# 只需要跑一次（要管理员密码）：建一个专门跑命令的低权限账号，装上执行器。
#   sudo bash install.sh              安装或更新
#   sudo bash install.sh --uninstall  全部撤掉（工作文件夹留着，不删里面的文件）
# 做的事只有这些：
#   1. 建隐藏账号和同名组 _hatchrun：不能登录、不在管理员组、也不在 staff 组
#   2. 把 hatch-run、hatch_run.py、hatch-run.sb 放进 /usr/local/libexec/hatch-connector（root 所有）
#   3. 在 /etc/sudoers.d/hatch-connector 放一条规则：你的账号可以用 _hatchrun 的身份跑 hatch-run，仅此一个
#   4. 建工作文件夹 /Users/Shared/hatch-workspace（_hatchrun 写，你能看能改）
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
HERE=$(cd "$(dirname "$0")" && pwd -P)
ACCOUNT=_hatchrun
DEST=/usr/local/libexec/hatch-connector
RULE=/etc/sudoers.d/hatch-connector
WORK=/Users/Shared/hatch-workspace
RUN_HOME=/var/hatchrun
OWNER=${SUDO_USER:-}
die() { echo "没有装：$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "请用 sudo 跑"
[ -n "$OWNER" ] && [ "$OWNER" != root ] || die "请从你平时的账号用 sudo 跑，不要直接用 root"
[[ "$OWNER" =~ ^[A-Za-z0-9_.-]+$ ]] || die "账号名里有不支持的字符"

if [ "${1:-}" = --uninstall ]; then
  ID=$(id -u "$ACCOUNT" 2>/dev/null || true)
  rm -f "$RULE"
  rm -rf "$DEST"
  dscl . -delete "/Users/$ACCOUNT" 2>/dev/null || true
  dscl . -delete "/Groups/$ACCOUNT" 2>/dev/null || true
  rm -rf "$RUN_HOME"
  # 只列出来，不按账号一把停掉（2026-12-29 的事故，见 docs/local-connector.md）
  left=$(ps -axo uid=,pid=,command= | awk -v u="$ID" 'u != "" && $1 == u')
  [ -z "$left" ] || printf '这个账号还有进程在跑，核对后按编号逐个停：\n%s\n' "$left"
  echo "已撤掉账号、执行器和规则。工作文件夹 $WORK 留着。"
  exit 0
fi

OWNER_HOME=$(dscl . -read "/Users/$OWNER" NFSHomeDirectory | awk '{print $2}')
[[ "$OWNER_HOME" == /Users/* ]] && [ -d "$OWNER_HOME" ] || die "找不到 $OWNER 的家目录"
/usr/bin/python3 -c '' 2>/dev/null || die "缺系统自带的 python3，先运行 xcode-select --install"

if ! dscl . -read "/Users/$ACCOUNT" >/dev/null 2>&1; then
  used=$( (dscl . -list /Users UniqueID; dscl . -list /Groups PrimaryGroupID) | awk '{print $2}')
  id=450
  while grep -qx "$id" <<<"$used"; do id=$((id + 1)); done
  [ "$id" -lt 500 ] || die "没有空闲的系统账号编号"
  dscl . -create "/Groups/$ACCOUNT"
  dscl . -create "/Groups/$ACCOUNT" PrimaryGroupID "$id"
  dscl . -create "/Groups/$ACCOUNT" Password '*'
  dscl . -create "/Users/$ACCOUNT"
  dscl . -create "/Users/$ACCOUNT" UniqueID "$id"
  dscl . -create "/Users/$ACCOUNT" PrimaryGroupID "$id"
  dscl . -create "/Users/$ACCOUNT" RealName "Hatch connector commands"
  dscl . -create "/Users/$ACCOUNT" NFSHomeDirectory "$RUN_HOME"
  dscl . -create "/Users/$ACCOUNT" UserShell /usr/bin/false
  dscl . -create "/Users/$ACCOUNT" Password '*'
  dscl . -create "/Users/$ACCOUNT" IsHidden 1
fi
for g in admin staff; do
  if dseditgroup -o checkmember -m "$ACCOUNT" "$g" >/dev/null 2>&1; then die "$ACCOUNT 在 $g 组里，不安全"; fi
done

install -d -o "$ACCOUNT" -g "$ACCOUNT" -m 700 "$RUN_HOME" "$RUN_HOME/tmp"
[ ! -L "$WORK" ] || die "$WORK 是一个链接"
[ -d "$WORK" ] || mkdir "$WORK"
chown -h "$ACCOUNT:$ACCOUNT" "$WORK"
chmod 755 "$WORK"
chmod -N "$WORK"
chmod +a "$OWNER allow list,search,add_file,add_subdirectory,delete_child,read,write,append,delete,execute,readattr,writeattr,readextattr,writeextattr,readsecurity,file_inherit,directory_inherit" "$WORK"

install -d -o root -g wheel -m 755 /usr/local/libexec "$DEST"
install -o root -g wheel -m 755 "$HERE/hatch-run" "$DEST/hatch-run"
install -o root -g wheel -m 644 "$HERE/hatch_run.py" "$DEST/hatch_run.py"
sed "s|@OWNER_HOME@|$OWNER_HOME|g" "$HERE/hatch-run.sb" > "$DEST/hatch-run.sb"
chown root:wheel "$DEST/hatch-run.sb"
chmod 644 "$DEST/hatch-run.sb"

tmp=$(mktemp /tmp/hatch-sudoers.XXXXXX)
echo "$OWNER ALL=($ACCOUNT) NOPASSWD: $DEST/hatch-run \"\"" > "$tmp"
visudo -cqf "$tmp" || { rm -f "$tmp"; die "sudo 规则没通过检查"; }
install -o root -g wheel -m 440 "$tmp" "$RULE"
rm -f "$tmp"

ask() { (echo "$1"; sleep 3) | sudo -u "$OWNER" sudo -n -u "$ACCOUNT" "$DEST/hatch-run"; }
got=$(ask '{"command":"device.health"}')
grep -q '"ok": true' <<<"$got" || die "装好了但自检没过：$got"
got=$(ask "{\"command\":\"system.run\",\"params\":{\"command\":\"ls $OWNER_HOME\"}}")
grep -q '"exit_code": 0' <<<"$got" && die "自检没过：这个账号竟然能看到 $OWNER_HOME，先别用"
echo "装好了：账号 $ACCOUNT、执行器、工作文件夹 $WORK，自检通过（它看不到你的家目录）。"
