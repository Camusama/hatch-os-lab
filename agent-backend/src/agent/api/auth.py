"""统一鉴权中间件：编排服务（:2024 / 各副本）唯一的一道门。

langgraph.json 的 http.app 指向 server.py 的 app（= api/hub.py 的接口套上这里的中间件），LangGraph 把它挂在
最外层，所以 /hub/*、/threads、/runs、/docs、/info 等全部端点都先过这里；业务代码不改。
只放行 GET /ok（存活探测，只回 {"ok":true}）和 CORS 预检（OPTIONS，不执行任何处理函数）。

三种身份：
  Authorization: Bearer <Supabase JWT>  用户。验签（项目公钥 JWKS）、验 iss/aud/exp，
      再查邮箱白名单和主人 UID，通过后把 UID 放进 db.current_uid，数据层据此走 RLS。
  Authorization: Internal <令牌>        本栈自己的进程互调（派子对话、补登记线程、语音慢脑），
      不带 UID，数据层按后台身份执行。令牌只在 .env 里，
      由 lg_client.py 显式带上；别处发出的请求不会带。
  Authorization: Connector <口令>       用户 Mac 上的连接器，只进得了 /link/*，进不了别的；/link/pair 只认请求里的一次性配对码。

配置缺失一律拒绝，不回落成放行；登录公钥拉不到也拒绝，但回 503 而不是「令牌无效」。凭证验完就从请求头里摘掉，不进 run 配置、检查点和日志。
"""
from __future__ import annotations

import asyncio
import functools
import hmac
import json
import logging
import os

import jwt

from agent.common import db
from agent.connector import links

_log = logging.getLogger(__name__)
OPEN_PATHS = {"/ok"}
PAIR_PATH = "/link/pair"   # 还没有口令，凭一次性配对码；links.pair 自己验


class Denied(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


@functools.lru_cache(maxsize=1)
def _jwks(base: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{base}/auth/v1/.well-known/jwks.json", lifespan=3600, timeout=8)


def verify_user(token: str) -> str:
    """返回主人 UID；不合格抛 Denied。"""
    base = _env("SUPABASE_URL").rstrip("/")
    if not base:
        raise Denied(401, "auth_not_configured")
    try:
        claims = jwt.decode(token, _jwks(base).get_signing_key_from_jwt(token).key,
                            algorithms=["ES256", "RS256"], audience="authenticated",
                            issuer=f"{base}/auth/v1",
                            options={"require": ["exp", "sub", "iss", "aud"]})
    except jwt.PyJWKClientConnectionError as exc:   # 令牌没验成，不是令牌不对：别让用户白白重新登录
        _log.warning("登录公钥拉不到，这次没法验令牌：%s", exc)
        raise Denied(503, "auth_unavailable") from None
    except Exception as exc:
        _log.info("登录令牌没通过校验：%s: %s", type(exc).__name__, exc)
        raise Denied(401, "invalid_token") from None
    allowed = {e.strip().lower() for e in _env("AUTH_ALLOWED_EMAILS").split(",") if e.strip()}
    if str(claims.get("email") or "").lower() not in allowed:
        raise Denied(403, "email_not_allowed")
    # 白名单邮箱但不是主人那个 UID = 另一个登录方式还没绑定过来，不许另起一份数据
    if claims["sub"] != _env("AUTH_OWNER_UID"):
        raise Denied(403, "identity_not_linked")
    return claims["sub"]


def _is_internal(token: str) -> bool:
    want = _env("INTERNAL_API_TOKEN")
    return bool(want) and hmac.compare_digest(token.encode(), want.encode())


class AuthMiddleware:
    """纯 ASGI（不用 BaseHTTPMiddleware，免得缓冲 SSE）。"""

    def __init__(self, app):
        self.app = app

    @staticmethod
    async def _identify(scope) -> str | None:
        """返回登录者的 UID，本栈自己的进程返回 None；都不是就抛 Denied。"""
        given = next((v.decode("latin-1") for k, v in scope["headers"]
                      if k == b"authorization"), "")
        scheme, _, token = given.partition(" ")
        scheme, token = scheme.lower(), token.strip()
        if scope["path"].startswith("/link/"):   # 连接器专用：别的身份进不来，它也去不了别处
            if scope["path"] != PAIR_PATH:
                scope["link_node"] = await asyncio.to_thread(links.identify, token) if scheme == "connector" and token else None
                if not scope["link_node"]:
                    raise Denied(401, "unknown_connector")
            return None
        if scheme == "internal" and _is_internal(token):
            return None
        if scheme == "bearer" and token:
            return await asyncio.to_thread(verify_user, token)
        raise Denied(401, "login_required")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        # LangGraph SDK 的进程内调用；root_path 由服务端设定，请求方伪造不了
        root = scope.get("root_path") or ""
        if root == "/noauth" or root.startswith("/noauth/"):
            return await self.app(scope, receive, send)
        method = scope.get("method", "GET")
        if method == "OPTIONS" or (method == "GET" and scope["path"] in OPEN_PATHS):
            return await self.app(scope, receive, send)
        try:
            uid = await self._identify(scope)
        except Denied as e:
            return await _reject(scope, send, e)
        scope = {**scope, "headers": [(k, v) for k, v in scope["headers"]
                                      if k != b"authorization"]}
        reset = db.current_uid.set(uid)
        try:
            await self.app(scope, receive, send)
        finally:
            db.current_uid.reset(reset)


async def _reject(scope, send, e: Denied):
    if scope["type"] == "websocket":
        return await send({"type": "websocket.close", "code": 1008})
    body = json.dumps({"error": e.code}).encode()
    await send({"type": "http.response.start", "status": e.status,
                "headers": [(b"content-type", b"application/json"),
                            (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
