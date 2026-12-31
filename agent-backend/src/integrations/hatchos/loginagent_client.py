"""安全盒登录代理（services/loginagent）的 HTTP 客户端。只拿得到「填好了」和打码账号。"""
import json
import os
import urllib.request

from integrations.hatchos import platform_client

URL = os.environ.get("LOGINAGENT_URL", "http://localhost:18082")


def fill(site: str) -> dict:
    """让登录代理给这个站点填登录表单。HTTP 报错与连不上都抛。"""
    platform_client.before(URL)
    req = urllib.request.Request(
        URL + "/fill", method="POST", data=json.dumps({"label": site}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())
