FROM python:3.13-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends fuse3 psmisc procps ca-certificates curl unzip && rm -rf /var/lib/apt/lists/*
# 和 E2B 的模板（services/microvm/build_template.py）同一版
RUN set -eu; v=1.76.1; arch=$(dpkg --print-architecture); case $arch in \
      arm64) sum=3eef4b7ed3f71f9d8c37ab63939caafb35f61441819bb91c53b4ce5c1181c698 ;; \
      amd64) sum=76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31 ;; \
    esac; n=rclone-v$v-linux-$arch; cd /tmp; curl -fsSLO https://downloads.rclone.org/v$v/$n.zip; \
    echo "$sum  $n.zip" | sha256sum -c; unzip -q $n.zip; install -m755 $n/rclone /usr/local/sbin/rclone; rm -rf rclone-*
COPY *.py /app/
CMD ["python3", "/app/keeper.py"]
