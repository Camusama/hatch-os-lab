"""edge 的 HTTP 客户端：进沙箱、找 peer、动检查点都走这一个门。出错不抛，返回带 error 的字典。"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from agent.clients import platform_client
from agent.common import runctx

DEFAULT_URL = "http://localhost:18088"


def url() -> str:
    return os.environ.get("EDGE_URL", DEFAULT_URL).rstrip("/")


def request(path: str, obj: dict | None, main_agent: bool = False,
            method: str = "POST", timeout: float = 15, look: bool = False) -> dict:
    """整台 VM 睡着时先等它醒再发；look=True 是只看一眼的，走观察口，不叫醒它。"""
    headers = {"Content-Type": "application/json"}
    if main_agent:   # 除了 /health 都是主 agent 专属，要带口令
        headers["X-Main-Agent-Token"] = os.environ.get("MAIN_AGENT_TOKEN", "")
        if runctx.approval_id():   # sentinel 自己还要核一遍批文，告诉它是哪一条
            headers["X-Approval-Id"] = str(runctx.approval_id())
    req = urllib.request.Request((platform_client.look(url()) if look else url()) + path, method=method, headers=headers,
                                 data=None if obj is None else json.dumps(obj).encode())
    try:
        if not look:
            platform_client.before(url())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return {"error": exc.read().decode()[:200], "status": exc.code}
    except Exception as exc:
        return {"error": f"edge unreachable: {exc}"}


def env_path(path: str, env: str) -> str:
    """env 选目标沙箱：main 不带参数，fork-<id> 带上。"""
    return path if env == "main" else f"{path}?env={urllib.parse.quote(env, safe='')}"
