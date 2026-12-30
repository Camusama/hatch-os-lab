FROM python:3.12-alpine
WORKDIR /app
# Hugging Face 工具层：装进镜像的 /opt/pylibs（技能运行时经 PYTHONPATH 引用）。
# 只有 transformers + tokenizers：PyTorch 没有 musl 轮子，装不上 alpine，
# 所以沙箱里能用的是分词器/配置/Hub 下载这类轻活，模型前向推理不在此列
# （要跑真推理得换 glibc 镜像或走推理 API）——如实标注，不冒充。
RUN pip install --no-cache-dir --target /opt/pylibs transformers tokenizers
COPY . /app
# 停容器时发 SIGINT：Python 收到就正常退出。默认的 SIGTERM 对 1 号进程无效，会等满 10 秒被强杀（137）。
# 不改成响应 SIGTERM：那样在沙箱里跑一句 pkill python3 就会把守护进程一起带走。
STOPSIGNAL SIGINT
CMD ["python3", "app.py"]
