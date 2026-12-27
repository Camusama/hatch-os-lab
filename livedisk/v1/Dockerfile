FROM golang:1.27-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends nbdkit-plugin-dev pkg-config && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY go.mod go.sum ./
COPY third_party third_party
RUN go mod download
COPY vol vol
COPY plugin plugin
COPY ldctl ldctl
COPY ext4ro ext4ro
COPY ldfs ldfs
# VM 只有 2 GiB 内存，-p 1 防止编译时 OOM 波及现网容器
RUN go vet ./vol ./ldctl ./ext4ro ./ldfs && go test -p 1 ./vol \
 && go build -p 1 -buildmode=c-shared -o /out/livedisk.so ./plugin \
 && CGO_ENABLED=0 go build -p 1 -o /out/ldctl ./ldctl \
 && CGO_ENABLED=0 go build -p 1 -o /out/ldfs ./ldfs \
 && GOOS=darwin GOARCH=arm64 CGO_ENABLED=0 go build -p 1 -o /out/ldfs-darwin-arm64 ./ldfs

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      nbdkit nbd-client e2fsprogs python3 ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /out/livedisk.so /out/ldctl /out/ldfs /out/ldfs-darwin-arm64 /usr/local/bin/
COPY inside.sh writer.py bench.py bench2.py /app/
CMD ["sleep", "infinity"]
