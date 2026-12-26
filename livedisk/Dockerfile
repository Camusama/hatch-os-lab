FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      nbdkit nbdkit-plugin-python nbd-client e2fsprogs python3 ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY r2.py r2disk.py inside.sh crashwriter.py /app/
CMD ["sleep", "infinity"]
