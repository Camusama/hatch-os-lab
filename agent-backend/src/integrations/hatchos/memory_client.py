"""记忆索引的客户端：按意思在用户的 Markdown 里找（services/memory，住在整台 VM 里，经 edge 的 /memory/search）。

只看一眼，绝不为它叫醒 VM：索引只是为了找得快，事实在文件里，睡着时直接翻文件就行。"""
from integrations.hatchos import edge_client, platform_client

SEARCH_TIMEOUT_S = 6


class Unavailable(Exception):
    pass


def search(query: str, limit: int = 5, among: str = "memory", timeout: float = SEARCH_TIMEOUT_S) -> list[dict]:
    """→ [{path, lines: [起, 止], text, score}]，最像的在前。among：memory 记忆和笔记，tasks 以前任务的回报。"""
    if platform_client.state(edge_client.url()) not in ("awake", "unknown"):
        raise Unavailable("整台 VM 睡着，索引在里面")
    found = edge_client.request("/memory/search", {"query": query, "limit": limit, "among": among},
                                main_agent=True, timeout=timeout, look=True)
    if "results" not in found:
        raise Unavailable(found.get("error") or "索引的回答认不出来")
    return found["results"]
