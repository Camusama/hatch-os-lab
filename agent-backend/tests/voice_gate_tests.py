#!/usr/bin/env python3
"""公网语音入口的门（voice/twilio_gate.py）的离线测试：不出网，不起服务。
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/voice_gate_tests.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "voice"))
import twilio_gate as G  # noqa: E402

BAD = 0
BASE = "https://voice.example.com"
FORM = [("To", "+18005551212"), ("CallSid", "CA1234567890ABCDE"), ("Digits", "1234"),
        ("From", "+14158675309"), ("Caller", "+14158675309")]
ENV = {"TWILIO_ACCOUNT_SID": "AC-test", "TWILIO_AUTH_TOKEN": "12345",
       "TWILIO_NUMBER": "+10000000000", "VOICE_PUBLIC_BASE": BASE}


def check(name, ok, detail=""):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name + (f"  —— {detail}" if detail and not ok else ""))


def handshake(path, signature="", query=b""):
    """走一次 WebSocket 握手，返回 (有没有放进里面的应用, 回给对方的消息)。"""
    inside, sent = [], []

    async def app(scope, receive, send):
        inside.append(scope["path"])

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    headers = [(b"x-twilio-signature", signature.encode())] if signature else []
    scope = {"type": "websocket", "path": path, "query_string": query, "headers": headers}
    asyncio.run(G.TwilioOnlyWebSockets(app)(scope, receive, send))
    return bool(inside), sent


def refused(result):
    return result == (False, [{"type": "websocket.close", "code": 1008}])


# Twilio 文档里的公开样例，确认算法和它一致
check("签名与 Twilio 文档样例一致",
      G.sign("12345", "https://mycompany.com/myapp.php?foo=1&bar=2", FORM) == "RSOYDt4T1cUTdK1PDd93/VVr8B8=",
      G.sign("12345", "https://mycompany.com/myapp.php?foo=1&bar=2", FORM))

good_form = G.sign("12345", BASE + "/twiml", FORM)
good_ws = G.sign("12345", "wss://voice.example.com/ws")

for key in ENV:   # 四项缺任何一项都不放行，签名对也不行
    os.environ.update(ENV)
    os.environ.pop(key)
    check(f"缺 {key}：/twiml 拒绝", not G.is_from_twilio(good_form, "/twiml", FORM))
    check(f"缺 {key}：/ws 拒绝", refused(handshake("/ws", good_ws)))

for key in ENV:
    os.environ.pop(key, None)
check("全没配时，拿空口令算出来的签名也不认",
      refused(handshake("/ws", G.sign("", "/ws"))) and not G.is_from_twilio(G.sign("", "/twiml"), "/twiml"))

os.environ.update(ENV)
check("配好后，签名对的 /twiml 放行", G.is_from_twilio(good_form, "/twiml", FORM))
check("没签名拒绝", not G.is_from_twilio("", "/twiml", FORM))
check("签名错拒绝", not G.is_from_twilio("wrong", "/twiml", FORM))
check("表单被改过拒绝", not G.is_from_twilio(good_form, "/twiml", FORM + [("X", "1")]))
check("配好后，签名对的 /ws 放行", handshake("/ws", good_ws) == (True, []))
for path in ("/ws", "/ws/abc", "/ws-client", "/ws-client/abc"):
    check(f"没签名的 {path} 拒绝", refused(handshake(path)))
check("别的路径不能借用 /ws 的签名", refused(handshake("/ws-client", good_ws)))
check("加了查询串就要重新签", refused(handshake("/ws", good_ws, b"a=1")))
sys.exit(1 if BAD else 0)
