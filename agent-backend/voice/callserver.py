#!/usr/bin/env python3
"""Voice 子 agent 的本机语音服务（:8091，只绑 127.0.0.1）。

三块职责：
- 页面语音模式的耳朵和嘴：POST /stt（wav → Whisper 本地识别）、
  POST /tts（文字 → Piper 本地合成 wav）。聊天页通过它自己的
  /api/voice 服务端路由转发进来，令牌只在服务端之间流转。
- Twilio 外呼面：POST /call 发起外呼、POST /twiml 返回媒体流 TwiML。
- GET /health 探活与配置状态（不需令牌，供主 agent 的状态查询）。

/stt /tts /call 需要请求头 X-Voice-Token 与本目录 .env 的
VOICE_API_TOKEN 一致（health 除外）。凭据不落日志、不回显。
"""
import asyncio
import base64
import hmac
import io
import json
import os
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path

from aiohttp import web
from dotenv import load_dotenv

_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")
STATE = _HERE / "state"
STATE.mkdir(exist_ok=True)
MODELS = _HERE / "models"

WHISPER_REPO = "mlx-community/whisper-medium-mlx"
_piper_voice = None


def twilio_env():
    return {
        "sid": os.getenv("TWILIO_ACCOUNT_SID", ""),
        "token": os.getenv("TWILIO_AUTH_TOKEN", ""),
        "number": os.getenv("TWILIO_NUMBER", ""),
        "public": os.getenv("VOICE_PUBLIC_BASE", "").rstrip("/"),
    }


def check_token(req):
    want = os.getenv("VOICE_API_TOKEN", "")
    # 没配口令 = 一律拒绝，不回落成放行
    return bool(want) and hmac.compare_digest(req.headers.get("X-Voice-Token", "").encode(), want.encode())


# ---------- 本地语音：STT / TTS ----------

def _stt_sync(wav_bytes: bytes) -> str:
    import mlx_whisper
    import numpy as np

    with wave.open(io.BytesIO(wav_bytes)) as w:
        frames = w.readframes(w.getnframes())
        sr = w.getframerate()
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if sr != 16000:
        # 页面侧已统一转 16k；这里只做兜底线性重采样
        n = int(len(audio) * 16000 / sr)
        audio = np.interp(
            np.linspace(0, len(audio), n, endpoint=False),
            np.arange(len(audio)),
            audio,
        ).astype(np.float32)
    result = mlx_whisper.transcribe(
        audio, path_or_hf_repo=WHISPER_REPO, language="zh", verbose=False
    )
    return (result.get("text") or "").strip()


def _tts_sync(text: str) -> bytes:
    global _piper_voice
    import numpy as np
    from piper_tts import PiperVoice

    if _piper_voice is None:
        _piper_voice = PiperVoice.load(MODELS / "zh_CN-huayan-medium.onnx")
    chunks = list(_piper_voice.synthesize(text))
    if not chunks:
        return b""
    sr = chunks[0].sample_rate
    pcm = np.concatenate([c.audio_int16_array for c in chunks])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.astype(np.int16).tobytes())
    return buf.getvalue()


async def stt(req):
    if not check_token(req):
        return web.json_response({"error": "bad token"}, status=403)
    data = await req.json()
    wav = base64.b64decode(data.get("audio_b64", ""))
    if len(wav) < 1000:
        return web.json_response({"text": ""})
    loop = asyncio.get_running_loop()
    text = await loop.run_in_executor(None, _stt_sync, wav)
    return web.json_response({"text": text})


async def tts(req):
    if not check_token(req):
        return web.json_response({"error": "bad token"}, status=403)
    data = await req.json()
    text = (data.get("text") or "").strip()[:600]
    if not text:
        return web.json_response({"error": "text required"}, status=400)
    loop = asyncio.get_running_loop()
    wav = await loop.run_in_executor(None, _tts_sync, text)
    return web.json_response(
        {"audio_b64": base64.b64encode(wav).decode(), "format": "wav"}
    )


# ---------- Twilio 外呼面 ----------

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
    if not check_token(req):
        return web.json_response({"error": "bad token"}, status=403)
    data = await req.json()
    number = (data.get("number") or "").strip()
    goal = (data.get("goal") or "").strip()
    brief = (data.get("brief") or "").strip()
    if not number:
        return web.json_response({"error": "number required"}, status=400)
    # 目标与背景先落盘：bot 在通话建立时读它（快脑开场 + 慢脑每次委派都带）
    (STATE / "latest-call.json").write_text(
        json.dumps(
            {"number": number, "goal": goal, "brief": brief, "ts": time.time()},
            ensure_ascii=False,
        )
    )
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
app.router.add_post("/stt", stt)
app.router.add_post("/tts", tts)
app.router.add_post("/twiml", twiml)
app.router.add_post("/call", call)

if __name__ == "__main__":
    web.run_app(app, host="127.0.0.1", port=8091)
