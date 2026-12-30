FROM debian:bookworm-slim
# 家目录文件服务：用户态 NFS 服务器（NFS-Ganesha），对外提供 NFSv4 导出。
# 这就是 EFS 的服务形态——一个独立的存储服务进程，靠网络协议（NFS）
# 把文件系统递给计算端挂载；数据落在它自己的卷上，和任何 VM 无关。
RUN apt-get update \
 && apt-get install -y --no-install-recommends nfs-ganesha nfs-ganesha-vfs python3 python3-pip \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --break-system-packages --no-cache-dir boto3==1.40.0
COPY ganesha.conf /etc/ganesha/ganesha.conf
COPY *.py /app/
COPY start.sh sandbox-files.sh /app/
RUN mkdir -p /export/home /var/run/ganesha && chmod +x /app/start.sh /app/sandbox-files.sh
CMD ["/app/start.sh"]
