#!/bin/sh
# 文件服务的几个进程：沙箱的文件接口（断了自己拉起来）、NFS-Ganesha（给 VM 挂载的脸）在后台，
# 只读 API（给编排层的脸）在前台。任一脸挂了容器就退出，由 compose 拉起。
/app/serve-sandbox-files.sh &
ganesha.nfsd -f /etc/ganesha/ganesha.conf -L STDERR &
sleep 3
exec python3 /app/homeapi.py
