"""本机连接器的协议规矩（无 I/O）：上限、批的是什么、什么时候算结果不明。消息形状照 meta/muse-gadget-sdk 的 link.*。

连接器那边（connector/hatch_connector.py）是单独装的程序，有自己的一份 content_of 和上限，tests/connector_tests.py 比对。
"""
import hashlib
import json

from agent.policy import approval

MAX_MESSAGE_BYTES = 256 * 1024
MAX_CONCURRENT = 4
DEFAULT_TIMEOUT_MS = 120_000
MAX_TIMEOUT_MS = 600_000
CODE_MINUTES = 5
POLL_S = 20            # 连接器一次最多挂多久等命令
OFFLINE_S = 30         # 这么久没有任何来往算断线：比 POLL_S 长，正常挂着等不会被误判
START_WAIT_S = 60      # 发出去这么久还没开始就取消；取消和开始抢同一行，只有一个成
RESULT_GRACE_S = 10    # 命令到时限之后，再等这么久收结果
READ_ONLY = {"device.health"}   # 不改东西也不读用户的文件，不用批文；其余每条都要


def run_seconds(params: dict) -> int:
    """system.run 最多跑几秒，和审批卡上写的是同一个数。只看批过的参数，不看信封上的 timeout_ms。"""
    return approval.command_timeout({"timeout": int(params["timeout_ms"]) // 1000} if "timeout_ms" in params else {})


def content_of(command: str, params: dict) -> str:
    """批文哈希的原文。跑命令的那种和审批卡上写的逐字相同，时限不是默认的也写在里面。"""
    if command == "system.run" and {"command"} <= set(params) <= {"command", "timeout_ms"}:
        return approval.action_content("host_exec", {"cmd": params["command"], "timeout": run_seconds(params)}, "host")
    return f"[env=host] {command} " + json.dumps(params, ensure_ascii=False, sort_keys=True)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def message_size(message: dict) -> int:
    return len(json.dumps(message).encode())


def lost(status: str, waited_s: float, silent_s: float, timeout_s: float) -> str | None:
    """还没等到结果的一条命令，现在该怎么收：cancel = 没开始，取消；unknown = 开始了但结果不明；None = 接着等。
    waited_s：从发出（没开始的）或开始（开始了的）算起。silent_s：连接器多久没有来往了。"""
    if status == "sent":
        return "cancel" if waited_s > START_WAIT_S or silent_s > OFFLINE_S else None
    if status == "started":
        return "unknown" if silent_s > OFFLINE_S or waited_s > timeout_s + RESULT_GRACE_S else None
    return None


def not_ready(node: dict | None) -> str:
    """本地电脑现在用不了的原因，空 = 可以用。"""
    if node is None:
        return "还没有配对：在「设置 → 本地电脑」里配对"
    if node["silent_s"] is None or node["silent_s"] > OFFLINE_S:
        return "连接器不在线：它没在你的 Mac 上运行，或者连不上后台"
    return node["problem"] or ""
