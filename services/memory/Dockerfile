# 记忆索引。模型在构建时下载好、钉死版本，跑起来不用联网。
FROM python:3.12-slim-trixie AS model
ARG REPO=https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726dd34fb83930e26aab4e9ac3899aa1fa78
RUN python3 -c "import sys, urllib.request as u; [u.urlretrieve(sys.argv[1] + '/' + f, '/' + f.split('/')[-1]) for f in ('onnx/model_quantized.onnx', 'tokenizer.json')]" "$REPO"
FROM python:3.12-slim-trixie
WORKDIR /app
# 钉版本：tokenizers 1.0 换了整套接口；onnxruntime 较新的版本在 Linux 上带遥测，读记忆的服务不要它
RUN pip install --no-cache-dir "numpy<3" "onnxruntime==1.23.2" "tokenizers<1" "psycopg[binary]>=3.2,<4"
COPY --from=model /model_quantized.onnx /tokenizer.json /model/
COPY . /app
USER nobody
CMD ["python3", "app.py"]
