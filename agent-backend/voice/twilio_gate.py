"""公网语音入口的门：/twiml 和 /ws 只认 Twilio 签过名的请求，没配好 Twilio 就一律拒绝。

签名规则见 Twilio 文档「Validating Requests」：用账号的 Auth Token 对「完整网址 + 按名字排序的
表单字段」做 HMAC-SHA1。媒体流的 WebSocket 握手也带同一个请求头，网址是 wss 开头，没有表单。
"""
import base64
import hashlib
import hmac
import os
from collections.abc import Iterable

SIGNATURE_HEADER = "X-Twilio-Signature"


def twilio_env() -> dict[str, str]:
    return {
        "sid": os.getenv("TWILIO_ACCOUNT_SID", ""),
        "token": os.getenv("TWILIO_AUTH_TOKEN", ""),
        "number": os.getenv("TWILIO_NUMBER", ""),
        "public": os.getenv("VOICE_PUBLIC_BASE", "").rstrip("/"),
    }


def stream_base(public: str) -> str:
    """公网地址换成媒体流用的 wss 地址。"""
    return public.replace("https://", "wss://").replace("http://", "ws://")


def sign(token: str, url: str, form: Iterable[tuple[str, str]] = ()) -> str:
    text = url + "".join(name + value for name, value in sorted(form))
    return base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha1).digest()).decode()


def is_from_twilio(given: str, path: str, form: Iterable[tuple[str, str]] = (), *, stream: bool = False) -> bool:
    """given 是请求带来的签名，path 含查询串。Twilio 四项缺一项就是 False，不回落成放行。"""
    env = twilio_env()
    if not all(env.values()) or not given:
        return False
    base = stream_base(env["public"]) if stream else env["public"]
    return hmac.compare_digest(given.encode(), sign(env["token"], base + path, form).encode())


class TwilioOnlyWebSockets:
    """套在 Pipecat runner 外面：所有 WebSocket 握手先验签，不合格的在接通之前就关掉（对方看到 403）。

    runner 自带的 /ws、/ws-client 都不验身份，接通就会起一场会话并能支使主 agent。
    普通 HTTP（本机的浏览器测试页）不受影响。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket" and not self._signed(scope):
            await receive()   # 先收下 websocket.connect，才能回 close
            return await send({"type": "websocket.close", "code": 1008})
        await self.app(scope, receive, send)

    @staticmethod
    def _signed(scope) -> bool:
        wanted = SIGNATURE_HEADER.lower().encode()
        given = next((v.decode("latin-1") for k, v in scope["headers"] if k == wanted), "")
        query = scope.get("query_string", b"").decode("latin-1")
        return is_from_twilio(given, scope["path"] + (f"?{query}" if query else ""), stream=True)
