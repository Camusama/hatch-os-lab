"""打电话的工具：语音子 agent 的状态与外呼。"""
import urllib.error

from langchain_core.tools import tool

from agent.clients import voice_client
from agent.tools import spec


@tool
@spec.declare(lambda action, **_: "external" if action == "call" else "read",
              content=lambda number, goal, brief, **_: f"打电话给 {number}：{goal}" + (f"\n背景：{brief}" if brief else ""))
def voice_agent(action: str, number: str = "", goal: str = "", brief: str = "") -> str:
    """语音子 agent（Pipecat）：一个能打电话的语音助理，和你共用同一个大脑，
    耳朵是本地 Whisper、嘴是本地 Piper，平时在浏览器里也能直接和它说话。
    action=status 查它是否在运行、电话（Twilio）是否已配置；
    action=call 让它给 number 打电话去办 goal 这件事（需要先配好 Twilio，
    没配好时它会明确告诉你缺什么，不会假装拨出）。
    打电话前，把当前对话里与这通电话有关的背景（对方是谁、来龙去脉、
    已谈定的点、要确认的问题）整理成 brief 一起传：电话那头的快脑会带着
    背景开场，慢脑办事时也会带着背景，不用对方在电话里重说一遍。"""
    if action == "status":
        return _status()
    if action != "call":
        return "action 只支持 status 或 call"
    if not number:
        return "action=call 需要 number（对方号码，E.164 格式如 +1...）"
    try:
        r = voice_client.call(number, goal, brief)
    except urllib.error.HTTPError as e:
        return f"外呼没发出去：{e.read().decode()[:300]}"
    except Exception as e:
        return f"外呼服务没响应：{e}"
    return f"已拨出：通话 sid={r.get('sid')}，状态 {r.get('status')}，对方 {r.get('to')}"


def _status() -> str:
    try:
        health = voice_client.health()
    except Exception as e:
        return f"语音子 agent 的外呼服务（{voice_client.CALL_URL}）没在运行：{e}"
    bot = f"运行中，浏览器打开 {voice_client.BOT_PAGE} 就能和它说话" if voice_client.bot_is_up() else "未运行"
    twilio = "已配置" if health.get("twilio_configured") else "未配置，缺 " + "、".join(health.get("missing", []))
    return f"语音 agent 本体：{bot}；外呼服务：运行中；Twilio：{twilio}"
