# hatch-home 容器：只管把 HatchOS VM 的家目录挂上。命令在别的容器（hatch-sandbox）里跑，够不着它
FROM python:3.13-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends e2fsprogs fuse3 ca-certificates curl && rm -rf /var/lib/apt/lists/*
# 和 E2B 的模板（services/microvm/build_template.py）同一版
RUN set -eu; v=1.4.2; arch=$(dpkg --print-architecture); case $arch in \
      arm64) sum=19f72a30d3642a2f7971c8c4a31d2647de62f19520716e85c3a777de5f4c9036 ;; \
      amd64) sum=79648a0a67145bf42ca4e8336578c13a5bbc9a0bd34df340b3b93dac1e975247 ;; \
    esac; n=juicefs-$v-linux-$arch.tar.gz; cd /tmp; curl -fsSLO --retry 3 https://github.com/juicedata/juicefs/releases/download/v$v/$n; \
    echo "$sum  $n" | sha256sum -c; tar xzf $n juicefs; install -m755 juicefs /usr/local/bin/juicefs; rm $n juicefs
COPY keeper.sh /app/
CMD ["sh", "/app/keeper.sh"]
