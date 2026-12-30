"""连接管理服务（controlplane/server.py）的 HTTP 客户端：看同伴连接，以及邀请、确认、断开、恢复、结束。"""
import json
import os
import urllib.request

DEFAULT_URL = "http://localhost:19090"


def request(path: str, body: dict | None = None) -> dict:
    """带 body 是 POST，不带是 GET。HTTP 报错与连不上都抛。"""
    req = urllib.request.Request(os.environ.get("CONTROLPLANE_URL", DEFAULT_URL) + path,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "X-Main-Agent-Token": os.environ.get("MAIN_AGENT_TOKEN", "")})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())
