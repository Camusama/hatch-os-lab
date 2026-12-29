import json
import os
import subprocess
import sys
import time
import urllib.request

TAG = sys.argv[1]
FREEZE_AT = int(sys.argv[2])
LANDED = "/tmp/m7-landed.txt"
ENV = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "HOME": "/Users/marcusyang"}
# docker 一律指向 hatch 专用 VM，不依赖默认 context（那是 homelab），见 docs/vm-topology.md
ENV["DOCKER_HOST"] = os.environ.get("DOCKER_HOST") or "unix:///Users/marcusyang/.colima-hatch/default/docker.sock"

seen = []
deadline = time.time() + 180
while time.time() < deadline:
    try:
        with urllib.request.urlopen("http://localhost:18088/inbox", timeout=3) as r:
            inbox = json.load(r)["inbox"]
    except Exception:
        time.sleep(0.01)
        continue
    for m in inbox:
        p = str(m.get("payload", ""))
        if p.startswith(TAG) and p not in seen:
            seen.append(p)
            with open(LANDED, "a") as f:
                f.write(p + "\n")
    if len(seen) >= FREEZE_AT:
        subprocess.run(
            ["docker", "compose", "pause", "edge", "sentinel"],
            cwd="/Users/marcusyang/hatch-os-lab",
            env=ENV,
            capture_output=True,
        )
        print(f"froze at {len(seen)}", flush=True)
        break
    time.sleep(0.01)
