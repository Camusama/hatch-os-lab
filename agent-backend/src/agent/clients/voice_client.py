"""语音子 agent 的 HTTP 客户端：外呼服务（voice/callserver.py）与本体（voice/bot.py）。
口令 VOICE_API_TOKEN 两边同值。"""
import json
import logging
import os
import urllib.request

_log = logging.getLogger(__name__)
CALL_URL = os.environ.get("VOICE_CALL_URL", "http://localhost:8091").rstrip("/")
BOT_PAGE = os.environ.get("VOICE_BOT_URL", "http://localhost:7860").rstrip("/") + "/client/"


def _call_server(method: str, path: str, payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        CALL_URL + path, method=method,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "X-Voice-Token": os.environ.get("VOICE_API_TOKEN", "")})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read())


def health() -> dict:
    """外呼服务的状态：{twilio_configured, missing}。连不上就抛。"""
    return _call_server("GET", "/health")


def call(number: str, goal: str, brief: str) -> dict:
    """拨出一通电话，返回 {sid, status, to}。HTTP 报错与连不上都抛。"""
    return _call_server("POST", "/call", {"number": number, "goal": goal, "brief": brief})


def bot_is_up() -> bool:
    """本体没有健康接口，看它的网页打不打得开。"""
    try:
        with urllib.request.urlopen(BOT_PAGE, timeout=8):
            return True
    except Exception as exc:
        _log.info("语音 agent 本体没在运行：%s", exc)
        return False
