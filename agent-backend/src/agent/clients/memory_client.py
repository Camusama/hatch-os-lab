"""记忆索引的客户端：按意思在用户的 Markdown 里找（services/memory，住在整台 VM 里，经 edge 的 /memory/search）。

只看一眼，绝不为它叫醒 VM：索引只是为了找得快，事实在文件里，睡着时直接翻文件就行。
不用 edge_client：那边要带批文编号，会牵出一整串依赖，说话前翻记忆用不着。"""
import json
import os
import urllib.error
import urllib.request

from agent.clients import platform_client

SEARCH_TIMEOUT_S = 6


class Unavailable(Exception):
    pass


def search(query: str, limit: int = 5, among: str = "memory", timeout: float = SEARCH_TIMEOUT_S) -> list[dict]:
    """→ [{path, lines: [起, 止], text, score}]，最像的在前。among：memory 记忆和笔记，tasks 以前任务的回报。"""
    edge = os.environ.get("EDGE_URL", "http://localhost:18088").rstrip("/")
    if platform_client.state(edge) not in ("awake", "unknown"):
        raise Unavailable("整台 VM 睡着，索引在里面")
    req = urllib.request.Request(platform_client.look(edge) + "/memory/search",
                                 data=json.dumps({"query": query, "limit": limit, "among": among}).encode(),
                                 headers={"Content-Type": "application/json", "X-Main-Agent-Token": os.environ.get("MAIN_AGENT_TOKEN", "")})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())["results"]
    except urllib.error.HTTPError as exc:
        raise Unavailable(exc.read().decode("utf-8", "replace")[:200]) from exc
    except (OSError, ValueError, KeyError) as exc:
        raise Unavailable(f"没有应答：{exc}") from exc
