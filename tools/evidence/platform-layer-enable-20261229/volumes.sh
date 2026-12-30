#!/bin/bash
# 每个本地卷一行：卷名、文件数、全部内容合起来的指纹。只读挂载；口令文件只出指纹，不出内容。
export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock
args=(); for v in $(docker volume ls -q | sort); do args+=(-v "$v:/v/$v:ro"); done
docker run --rm --network none "${args[@]}" alpine sh -c 'for d in /v/*; do n=$(find $d -type f | wc -l); h=$(find $d -type f -exec sha256sum {} + | sort | sha256sum | cut -c1-16); echo "$(basename $d) $n $h"; done'
