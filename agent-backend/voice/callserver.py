#!/usr/bin/env python3
"""Voice 子 agent 的本机语音服务（:8091，只绑 127.0.0.1）。

三块职责：
- 页面语音模式的耳朵和嘴：POST /stt（wav → Whisper 本地识别）、
  POST /tts（文字 → Piper 本地合成 wav）。聊天页通过它自己的
  /api/voice 服务端路由转发进来，令牌只在服务端之间流转。
- Twilio 外呼面：POST /call 发起外呼、POST /twiml 返回媒体流 TwiML。
- GET /health 探活与配置状态（不需令牌，供主 agent 的状态查询）。

/stt /tts /call 需要请求头 X-Voice-Token 与本目录 .env 的
VOICE_API_TOKEN 一致；/twiml 只认 Twilio 的签名（twilio_gate.py），没配好 Twilio 一律 403。
/health 不用口令，隧道不转发它。凭据不落日志、不回显。
"""
import asyncio
import base64
import functools
import hmac
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path

from aiohttp import web
from dotenv import load_dotenv

import call_prep
from twilio_gate import SIGNATURE_HEADER, is_from_twilio, stream_base, twilio_env

_HERE = Path(__file__).resolve().parent
load_dotenv(_HERE / ".env")
MODELS = _HERE / "models"

WHISPER_REPO = "mlx-community/whisper-medium-mlx"
WHISPER_RATE = 16000     # Whisper 只吃 16k 采样
MIN_WAV_BYTES = 1000     # 比这还短只有文件头，不值得识别
MAX_TTS_CHARS = 600
_piper_voice = None


def needs_token(handler):
    """要口令的路由。没配口令 = 一律拒绝，不回落成放行。"""
    @functools.wraps(handler)
    async def guarded(req):
        expected = os.getenv("VOICE_API_TOKEN", "")
        given = req.headers.get("X-Voice-Token", "")
        if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
            return web.json_response({"error": "bad token"}, status=403)
        return await handler(req)
    return guarded


# ---------- 本地语音：STT / TTS ----------

def _transcribe(wav_bytes: bytes) -> str:
    import mlx_whisper
    import numpy as np

    with wave.open(io.BytesIO(wav_bytes)) as w:
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if rate != WHISPER_RATE:
        # 页面侧已统一转 16k；这里只做兜底线性重采样
        n = int(len(audio) * WHISPER_RATE / rate)
        audio = np.interp(
            np.linspace(0, len(audio), n, endpoint=False),
            np.arange(len(audio)),
            audio,
        ).astype(np.float32)
    result = mlx_whisper.transcribe(
        audio, path_or_hf_repo=WHISPER_REPO, language="zh", verbose=False
    )
    return (result.get("text") or "").strip()


def _synthesize(text: str) -> bytes:
    global _piper_voice
    import numpy as np
    from piper_tts import PiperVoice

    if _piper_voice is None:
        _piper_voice = PiperVoice.load(MODELS / "zh_CN-huayan-medium.onnx")
    chunks = list(_piper_voice.synthesize(text))
    if not chunks:
        return b""
    pcm = np.concatenate([c.audio_int16_array for c in chunks])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(chunks[0].sample_rate)
        w.writeframes(pcm.astype(np.int16).tobytes())
    return buf.getvalue()


@needs_token
async def stt(req):
    data = await req.json()
    wav = base64.b64decode(data.get("audio_b64", ""))
    if len(wav) < MIN_WAV_BYTES:
        return web.json_response({"text": ""})
    loop = asyncio.get_running_loop()
    text = await loop.run_in_executor(None, _transcribe, wav)
    return web.json_response({"text": text})


@needs_token
async def tts(req):
    data = await req.json()
    text = (data.get("text") or "").strip()[:MAX_TTS_CHARS]
    if not text:
        return web.json_response({"error": "text required"}, status=400)
    loop = asyncio.get_running_loop()
    wav = await loop.run_in_executor(None, _synthesize, text)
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
    form = [(k, v) for k, v in (await req.post()).items() if isinstance(v, str)]
    if not is_from_twilio(req.headers.get(SIGNATURE_HEADER, ""), req.path_qs, form):
        return web.json_response({"error": "twilio signature required"}, status=403)
    goal = call_prep.latest().get("goal", "")
    wss = stream_base(twilio_env()["public"]) + "/ws"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response><Connect>"
        f'<Stream url="{wss}">'
        f'<Parameter name="goal" value="{goal}"/>'
        "</Stream></Connect></Response>"
    )
    return web.Response(text=xml, content_type="text/xml")


@needs_token
async def call(req):
    data = await req.json()
    number = (data.get("number") or "").strip()
    goal = (data.get("goal") or "").strip()
    brief = (data.get("brief") or "").strip()
    if not number:
        return web.json_response({"error": "number required"}, status=400)
    # 目标与背景先落盘：bot 在通话建立时读它（快脑开场 + 慢脑每次委派都带）
    call_prep.save(number, goal, brief)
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
    try:
        placed = _place_call(env, number)
    except urllib.error.HTTPError as e:
        return web.json_response(
            {"error": f"twilio api {e.code}", "detail": e.read().decode()[:300]},
            status=502,
        )
    return web.json_response(
        {"sid": placed.get("sid"), "status": placed.get("status"), "to": number}
    )


def _place_call(env: dict, number: str) -> dict:
    """让 Twilio 拨号；接通后它来 /twiml 取媒体流地址。返回 Twilio 的回执。"""
    form = {"From": env["number"], "To": number, "Url": env["public"] + "/twiml"}
    auth = base64.b64encode(f"{env['sid']}:{env['token']}".encode()).decode()
    request = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{env['sid']}/Calls.json",
        data=urllib.parse.urlencode(form).encode(),
        method="POST",
        headers={"Authorization": f"Basic {auth}"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read())


app = web.Application()
app.router.add_get("/health", health)
app.router.add_post("/stt", stt)
app.router.add_post("/tts", tts)
app.router.add_post("/twiml", twiml)
app.router.add_post("/call", call)

if __name__ == "__main__":
    web.run_app(app, host="127.0.0.1", port=8091)
