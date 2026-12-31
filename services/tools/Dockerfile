# 工具盘：内容灌进一个卷，只读地挂进执行间的 /opt/tools（对应 Muse 那块只读工具镜像）。
# 和执行间的系统分开：工具升级只换这一个卷，用户装的软件不受影响；命令改不了这里的东西。
FROM node:22-trixie-slim AS node
FROM python:3.12-slim-trixie AS build
RUN pip install --no-cache-dir uv \
 && uv pip install --no-cache --target /tools/pylibs \
      transformers tokenizers requests pandas openpyxl pypdf python-docx \
 && mkdir -p /tools/bin && cp "$(command -v uv)" /tools/bin/
COPY --from=node /usr/local/bin/node /tools/bin/node
COPY --from=node /usr/local/lib/node_modules /tools/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /tools/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /tools/bin/npx \
 && find /tools -name __pycache__ -prune -exec rm -rf {} +
FROM debian:trixie-slim
COPY --from=build /tools /tools
CMD ["true"]
