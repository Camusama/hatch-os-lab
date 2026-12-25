FROM python:3.12-slim
# 换到 debian 基底是为了 NFS 客户端（nfs-common）：家目录从本地卷改为
# 开机时从文件服务挂载（见 entrypoint.sh）。
RUN apt-get update \
 && apt-get install -y --no-install-recommends nfs-common \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . /app
RUN chmod +x /app/entrypoint.sh
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python3", "app.py"]
