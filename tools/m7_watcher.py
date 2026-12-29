#!/usr/bin/env python3
"""m7-drill.sh 的看守：盯着收件箱，第 N 条演练消息一落地就冻住 edge 与 sentinel，
造出「有一步正在途中、结果未知」的状态。落地的消息逐行写进 LANDED，供演练脚本核对。

用法：m7_watcher.py <消息前缀> <第几条时冻住>
"""
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
INBOX = urllib.request.Request("http://localhost:18088/inbox", headers={"X-Main-Agent-Token": next(
    (line.partition("=")[2].strip() for line in (ROOT / ".env").read_text().splitlines()
     if line.startswith("MAIN_AGENT_TOKEN=")), "")})   # 口令只在仓库根 .env
LANDED = "/tmp/m7-landed.txt"
WATCH_S = 180
POLL_S = 0.01   # 一步只要约 9 毫秒，盯得慢就错过了
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
DOCKER_ENV = {
    "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
    "HOME": str(pathlib.Path.home()),
    "DOCKER_HOST": os.environ.get("DOCKER_HOST")
    or f"unix://{pathlib.Path.home()}/.colima-hatch/default/docker.sock",
}


def inbox_payloads():
    """收件箱里全部消息的内容；这一次没读到就当是空的，下一轮再读。"""
    try:
        with urllib.request.urlopen(INBOX, timeout=3) as r:
            return [str(m.get("payload", "")) for m in json.load(r)["inbox"]]
    except Exception:
        return []


def freeze():
    subprocess.run(["docker", "compose", "pause", "edge", "sentinel"],
                   cwd=ROOT, env=DOCKER_ENV, capture_output=True)


def main(prefix, freeze_at):
    landed = []
    deadline = time.time() + WATCH_S
    while time.time() < deadline:
        for payload in inbox_payloads():
            if payload.startswith(prefix) and payload not in landed:
                landed.append(payload)
                with open(LANDED, "a") as f:
                    f.write(payload + "\n")
        if len(landed) >= freeze_at:
            freeze()
            print(f"froze at {len(landed)}", flush=True)
            return
        time.sleep(POLL_S)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
