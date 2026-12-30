#!/bin/bash
# 存储 VM 里的启动入口：和 VM 共用网络，所以 NFS 只绑它在两台 VM 内网里的那个地址。
# 绑 0.0.0.0 的话，Colima 会把 2049 转到 Mac 的所有网卡上，局域网里谁都能挂。
set -euo pipefail
ip=$(python3 -c 'import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("192.168.5.2", 9)); print(s.getsockname()[0])')
[[ $ip == 192.168.5.* ]] || { echo "拿不到 VM 内网地址：$ip" >&2; exit 1; }
sed "s/^NFS_Core_Param {/&\n    Bind_addr = $ip;/" /app/ganesha.conf > /etc/ganesha/ganesha.conf
/app/sandbox-files.sh mount
cat /app/sandbox-export.conf >> /etc/ganesha/ganesha.conf
/app/sandbox-files.sh serve &
(while true; do python3 /app/microvm_api.py || true; echo "[microvm_api] 接口断了，重新起"; sleep 1; done) &   # 直接读写 R2，不碰盘
exec /app/start-prod.sh
