"""按意思在用户记过的东西里找。文件只有一份，在 R2；索引有两份，用哪一份看这条对话的命令在哪跑：

  选了 HatchOS（Sprites）   用那台机器里的。它睡着就叫醒，几秒；对照的就是 Muse：话一来，机器就醒
  其余                      用 HatchOS VM 里的，绝不为了找东西叫醒它
用不了一律抛 Unavailable，调用方改成直接翻文件。
"""
import logging

from agent.compute import cells, computes, providers
from integrations.hatchos import memory_client
from integrations.hatchos.memory_client import Unavailable

_log = logging.getLogger(__name__)


def _end() -> str:
    try:
        return computes.current()
    except Exception as exc:
        _log.warning("查不到这条对话在哪一端，记忆按 HatchOS VM 里的找：%s", exc)
        return computes.HATCHOS


def search(query: str, limit: int = 5, among: str = "memory", timeout: float = memory_client.SEARCH_TIMEOUT_S) -> list[dict]:
    """→ [{path, lines: [起, 止], text, score}]，最像的在前。among：memory 记忆和笔记，tasks 以前任务的回报。
    timeout 是索引自己最多想几秒，叫醒机器的那几秒不算在里面。"""
    end = _end()
    machine = providers.cloud(end) if end in providers.CLOUD else None
    if machine is None or not machine.own_index:
        return memory_client.search(query, limit=limit, among=among, timeout=timeout)
    asleep = cells.wake_cloud(end)
    if asleep:
        raise Unavailable(asleep)
    return machine.search_memory(query, limit, among, timeout)
