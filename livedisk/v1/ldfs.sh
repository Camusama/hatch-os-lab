#!/bin/bash
# ldfs 宿主入口。优先用 Mac 主机原生二进制（~/.local/bin/ldfs）：读路径是
# 纯 Go（R2 拼镜像 + ext4 解析），不需要任何常驻服务、不挂载、不需要 root；
# 写路径用 brew e2fsprogs 的 debugfs/e2fsck（环境变量 DEBUGFS_BIN/E2FSCK_BIN
# 可覆盖）。原生二进制不在时，退回 livedisk 镜像的一次性容器（docker run
# --rm，跑完即退——同样是一次性进程，不是服务）；容器模式下 put 的本地
# 文件路径不可见，写操作请用原生模式。
set -euo pipefail
cd "$(dirname "$0")"
if [ -x "$HOME/.local/bin/ldfs" ]; then
  # 注意：macOS 的 bash 3.2 用 . <(进程替换) 会读到空文件，必须走临时文件。
  ENVF=$(mktemp); trap 'rm -f "$ENVF"' EXIT
  grep '^R2_' ../../.env > "$ENVF"
  set -a; . "$ENVF"; set +a
  export DEBUGFS_BIN=${DEBUGFS_BIN:-/opt/homebrew/opt/e2fsprogs/sbin/debugfs}
  export E2FSCK_BIN=${E2FSCK_BIN:-/opt/homebrew/opt/e2fsprogs/sbin/e2fsck}
  exec "$HOME/.local/bin/ldfs" "$@"
fi
exec docker run --rm --env-file <(grep '^R2_' ../../.env) hatchos/livedisk:v1 ldfs "$@"
