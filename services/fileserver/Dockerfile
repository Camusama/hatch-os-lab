# 文件服务装进容器的样子，VPS 用它跑文件服务（deploy/vps/），Sprites 里用它跑只读的 notes.py（deploy/sprites/）。这台 Mac 上它是一个进程，不用镜像
FROM python:3.13-slim-trixie
RUN pip install --no-cache-dir boto3==1.40.0
COPY *.py /app/
CMD ["python3", "/app/r2api.py"]
