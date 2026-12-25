#!/usr/bin/env python3
"""Voice 子 agent 的电话外呼面（与 bot.py 的 runner 分开的一个小服务）。

职责只有两件，都是 Twilio 外呼的标准形状：
- POST /call {number, goal}：把本次通话目标存进 state/latest-call.json，
  再调 Twilio REST API 发起外呼；Twilio 接通后会来取 /twiml。
- POST /twiml：返回 TwiML，把媒体流 <Stream> 指到 bot 的 wss 入口，
  并把 goal 作为 <Parameter> 随流传给 bot（bot 侧另有 latest-call.json 兜底）。

凭据只从本目录 .env 读（TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN /
TWILIO_NUMBER / VOICE_PUBLIC_BASE），不落日志、不回显。
未配置时 /call 明确返回缺什么，绝不假装拨出。

运行：.venv/bin/python callserver.py（绑 127.0.0.1:8091，只对本机）。
"""
import base64
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

from aiohttp import web
from dotenv import load_dotenv

_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")
STATE = _HERE / "state"
STATE.mkdir(exist_ok=True)


def twilio_env():
    return {
        "sid": os.getenv("TWILIO_ACCOUNT_SID", ""),
        "token": os.getenv("TWILIO_AUTH_TOKEN", ""),
        "number": os.getenv("TWILIO_NUMBER", ""),
        "public": os.getenv("VOICE_PUBLIC_BASE", "").rstrip("/"),
    }


async def health(req):
    env = twilio_env()
    return web.json_response(
        {
            "ok": True,
            "service": "voice-callserver",
            "twilio_configured": all(env.values()),
            "missing": [k for k, v in env.items() if not v],
        }
    )


async def twiml(req):
    env = twilio_env()
    goal = ""
    try:
        goal = json.loads((STATE / "latest-call.json").read_text()).get("goal", "")
    except Exception:
        pass
    public = env["public"] or "https://UNCONFIGURED"
    wss = public.replace("https://", "wss://").replace("http://", "ws://") + "/ws"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response><Connect>"
        f'<Stream url="{wss}">'
        f'<Parameter name="goal" value="{goal}"/>'
        "</Stream></Connect></Response>"
    )
    return web.Response(text=xml, content_type="text/xml")


async def call(req):
    data = await req.json()
    number = (data.get("number") or "").strip()
    goal = (data.get("goal") or "").strip()
    if not number:
        return web.json_response({"error": "number required"}, status=400)
    env = twilio_env()
    missing = [k for k, v in env.items() if not v]
    if missing:
        return web.json_response(
            {
                "error": "twilio not configured",
                "missing": missing,
                "hint": "在本目录 .env 填好 TWILIO_* 与 VOICE_PUBLIC_BASE 后重启本服务",
            },
            status=400,
        )
    (STATE / "latest-call.json").write_text(
        json.dumps(
            {"number": number, "goal": goal, "ts": time.time()},
            ensure_ascii=False,
        )
    )
    form = urllib.parse.urlencode(
        {
            "From": env["number"],
            "To": number,
            "Url": env["public"] + "/twiml",
        }
    ).encode()
    r = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{env['sid']}/Calls.json",
        data=form,
        method="POST",
    )
    auth = base64.b64encode(f"{env['sid']}:{env['token']}".encode()).decode()
    r.add_header("Authorization", f"Basic {auth}")
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            d = json.loads(resp.read())
        return web.json_response(
            {"sid": d.get("sid"), "status": d.get("status"), "to": number}
        )
    except urllib.error.HTTPError as e:
        return web.json_response(
            {"error": f"twilio api {e.code}", "detail": e.read().decode()[:300]},
            status=502,
        )


app = web.Application()
app.router.add_get("/health", health)
app.router.add_post("/twiml", twiml)
app.router.add_post("/call", call)

if __name__ == "__main__":
    web.run_app(app, host="127.0.0.1", port=8091)
