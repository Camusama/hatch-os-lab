"""慢脑客户端：把电话里办不了的事交给主 agent（LangGraph），等它办完拿回一句话。"""
import json
import os
import urllib.request
from pathlib import Path

import aiohttp

BASE_URL = os.getenv("SLOW_BRAIN_URL", "http://localhost:2024").rstrip("/")
# 接口要鉴权，本栈进程互调用内部令牌（见 src/agent/api/auth.py）
AUTH = {"Authorization": f"Internal {os.getenv('INTERNAL_API_TOKEN', '')}"}
THREAD_FILE = Path(__file__).resolve().parent / "state" / "slow-thread.json"
RUN_TIMEOUT_S = 240


class SlowBrain:
    """语音通道共用一个持久线程，跨通话保留上下文。"""

    def __init__(self):
        self._thread_id = None

    async def ask(self, task: str, brief: str = "") -> str:
        thread_id = self._ensure_thread()
        background = f"【通话背景】{brief}\n" if brief else ""
        prompt = (
            background
            + f"【来自电话语音通道】对方在电话里提出：{task}\n"
            "请办妥后用一两句简短的口语中文给出最终结果（电话里要念出来，"
            "不要 markdown、不要列表、不要解释过程）。"
        )
        payload = {
            "assistant_id": "agent",
            "input": {"messages": [{"type": "human", "content": prompt}]},
        }
        timeout = aiohttp.ClientTimeout(total=RUN_TIMEOUT_S)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{BASE_URL}/threads/{thread_id}/runs/wait", json=payload, headers=AUTH
            ) as response:
                state = await response.json()
        return last_reply(state.get("messages", [])) or "（慢脑没有给出结果）"

    def _ensure_thread(self) -> str:
        if not self._thread_id:
            self._thread_id = _saved_thread() or _create_thread()
        return self._thread_id


def last_reply(messages: list[dict]) -> str:
    """最后一条有文字的 AI 消息；一条都没有返回空串。"""
    for message in reversed(messages):
        if message.get("type") == "ai":
            text = _text_of(message.get("content"))
            if text:
                return text
    return ""


def _text_of(content) -> str:
    """消息内容可能是字符串，也可能是分块列表。"""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
    return ""


def _saved_thread() -> str | None:
    try:
        return json.loads(THREAD_FILE.read_text())["thread_id"]
    except Exception:   # 第一次用，或文件坏了：另建一条
        return None


def _create_thread() -> str:
    request = urllib.request.Request(
        BASE_URL + "/threads",
        method="POST",
        data=json.dumps({"metadata": {"graph_id": "agent"}}).encode(),
        headers={"Content-Type": "application/json", **AUTH},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        thread_id = json.loads(response.read())["thread_id"]
    THREAD_FILE.parent.mkdir(exist_ok=True)
    THREAD_FILE.write_text(json.dumps({"thread_id": thread_id}))
    return thread_id
