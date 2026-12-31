# 生产 fileserver：livedisk 活盘 + Ganesha/homeapi 两张脸。
# 构建上下文是仓库根目录（要同时拿 services/fileserver 的应用文件和 livedisk 的运行时）。
#   docker build -f livedisk/v1/fileserver/Dockerfile -t hatchos/fileserver-livedisk:1.0 .
# 与 services/fileserver 的区别只有一处：/export/home 不再是 docker 卷，
# 而是 livedisk 卷（ext4 on NBD on R2）在容器内挂上去的。应用文件直接复用，不复制改版。
FROM hatchos/livedisk:v1
RUN apt-get update && apt-get install -y --no-install-recommends \
      nfs-ganesha nfs-ganesha-vfs \
    && rm -rf /var/lib/apt/lists/*
COPY services/fileserver/own_disk/ganesha.conf /etc/ganesha/ganesha.conf
COPY services/fileserver/own_disk/homeapi.py services/fileserver/own_disk/checkpoints.py /app/
COPY livedisk/v1/fileserver/start-prod.sh livedisk/v1/fileserver/prod-inside.sh /app/
RUN mkdir -p /export/home /export/.checkpoints /var/run/ganesha \
    && chmod +x /app/start-prod.sh /app/prod-inside.sh
CMD ["/app/start-prod.sh"]
