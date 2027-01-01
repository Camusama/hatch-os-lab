# 执行间（runtime cell 里跑命令的那一半）：一台能装软件的 Debian。
# 镜像这几层只读；命令写的东西进这个容器自己的可写层，换一台就没了，装过的软件由 software.py 照账本装回来。
FROM python:3.12-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq less make procps ripgrep unzip xz-utils zip \
 && rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/docker-clean \
 && printf 'Dir::Cache::archives "/var/cache/hatch/apt";\nAPT::Install-Recommends "0";\nAPT::Keep-Downloaded-Packages "1";\nAcquire::http::Pipeline-Depth "0";\n' \
      > /etc/apt/apt.conf.d/90hatch \
 # 工具盘排在后面：用户自己装的同名包优先
 && echo /opt/tools/pylibs > "$(python3 -c 'import site; print(site.getsitepackages()[0])')/hatch-tools.pth"
RUN ln -s /root/workspace /workspace && ln -s /root/skills /skills   # 都在家目录里，家目录从外面挂来
WORKDIR /app
COPY . /app
RUN python3 software.py baseline
# npm 装的全局工具进 ~/.local：工具盘是只读的，而家目录换机器也在
ENV NPM_CONFIG_PREFIX=/root/.local \
    PATH=/root/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/opt/tools/bin \
    DEBIAN_FRONTEND=noninteractive PIP_CACHE_DIR=/var/cache/hatch/pip PIP_ROOT_USER_ACTION=ignore \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
# 停容器时发 SIGINT：Python 收到就正常退出。默认的 SIGTERM 对 1 号进程无效，会等满 10 秒被强杀（137）。
# 不改成响应 SIGTERM：那样在沙箱里跑一句 pkill python3 就会把守护进程一起带走。
STOPSIGNAL SIGINT
CMD ["python3", "app.py"]
