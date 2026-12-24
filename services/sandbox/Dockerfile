FROM python:3.12-alpine
WORKDIR /app
# Hugging Face 工具层：装进镜像的 /opt/pylibs（技能运行时经 PYTHONPATH 引用）。
# 只有 transformers + tokenizers：PyTorch 没有 musl 轮子，装不上 alpine，
# 所以沙箱里能用的是分词器/配置/Hub 下载这类轻活，模型前向推理不在此列
# （要跑真推理得换 glibc 镜像或走推理 API）——如实标注，不冒充。
RUN pip install --no-cache-dir --target /opt/pylibs transformers tokenizers
COPY . /app
CMD ["python3", "app.py"]
