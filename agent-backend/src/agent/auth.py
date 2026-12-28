"""统一鉴权中间件：编排服务（:2024 / 各副本）唯一的一道门。

langgraph.json 的 http.app 指向这里的 app（= hub.app 套上中间件），LangGraph 把它挂在
最外层，所以 /hub/*、/threads、/runs、/docs、/info 等全部端点都先过这里；业务代码不改。
只放行 GET /ok（存活探测，只回 {"ok":true}）和 CORS 预检（OPTIONS，不执行任何处理函数）。

两种身份：
  Authorization: Bearer <Supabase JWT>  用户。验签（项目公钥 JWKS）、验 iss/aud/exp，
      再查邮箱白名单和主人 UID，通过后把 UID 放进 db.current_uid，数据层据此走 RLS。
  Authorization: Internal <令牌>        本栈自己的进程互调（派子对话、补登记线程、语音慢脑），
      不带 UID，数据层按后台身份执行。令牌只在 .env 里。

配置缺失一律拒绝，不回落成放行。凭证验完就从请求头里摘掉，不进 run 配置、检查点和日志。
"""
from __future__ import annotations

import asyncio
import functools
import hmac
import json
import os
import urllib.request
from urllib.parse import urlsplit

import jwt

from agent import db

OPEN_PATHS = {"/ok"}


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
    except Exception:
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
        given = next((v.decode("latin-1") for k, v in scope["headers"]
                      if k == b"authorization"), "")
        scheme, _, token = given.partition(" ")
        try:
            if scheme.lower() == "internal" and _is_internal(token.strip()):
                uid = None
            elif scheme.lower() == "bearer" and token.strip():
                uid = await asyncio.to_thread(verify_user, token.strip())
            else:
                raise Denied(401, "login_required")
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


# ---------------------------------------------------------------- 本进程发出的内部调用

class _InternalCalls(urllib.request.BaseHandler):
    """hub / graph 用 urllib 回调编排服务自己；只对这一个地址自动带内部令牌。"""

    def http_request(self, req):
        base = urlsplit(os.environ.get("SUBAGENT_BASE_URL", "http://localhost:2024"))
        if req.host == base.netloc and not req.has_header("Authorization"):
            # unredirected：跳转到别处时不会带过去
            req.add_unredirected_header("Authorization", f"Internal {_env('INTERNAL_API_TOKEN')}")
        return req


urllib.request.install_opener(urllib.request.build_opener(_InternalCalls))

from agent.hub import app  # noqa: E402

app.add_middleware(AuthMiddleware)
