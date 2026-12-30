#!/bin/sh
# 开机装配：家目录不在本机——先把文件服务导出的那块（在哪台由 HOME_NFS 说）
# NFS 挂到 /home，挂好才启动本体。存储服务没就绪就等它，和编排层等 VM、
# VM 等存储是同一条纪律：每层只认自己的依赖，不认对方的生死。
mkdir -p /home
i=0
while [ $i -lt 30 ]; do
  if mount -t nfs4 -o vers=4.1,hard "${HOME_NFS:-hatch-fileserver}":/home /home 2>/tmp/mount.err; then
    echo "[entrypoint] /home mounted from ${HOME_NFS:-hatch-fileserver} (NFSv4)"
    break
  fi
  i=$((i + 1))
  echo "[entrypoint] waiting for fileserver ($i)... $(cat /tmp/mount.err)"
  sleep 2
done
exec "$@"
