"""Fly.io Sprites 的 HTTP 客户端（Sprites 2，接口版本 2026-12-01）。只管发请求、认错误；怎么用它在 vm_sprites.py。

文档：https://docs.fly.io/sprites/api/2026-12-01/index.md
令牌只从环境变量 SPRITES_TOKEN 读（agent-backend/.env），不进日志，也不进报错文字。
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.sprites.dev/v1"
VERSION = "2026-12-01"
_WORDS = {
    "free_plan_limit": "Sprites 免费档最多 3 台机器，已经满了",
    "org_limit_exceeded": "同时开着的 Sprites 机器到上限了",
    "sprite_spend_limit_reached": "这台 Sprites 机器到了本月花费上限，已经停了",
    "rate_limited": "Sprites 说请求太频繁，稍后再试",
}


class SpritesError(RuntimeError):
    """接口明确回了错误。status 是 HTTP 码（流里报的错是 200），code 是机器码。"""

    def __init__(self, status: int, code: str, message: str):
        self.status, self.code = status, code
        super().__init__(_WORDS.get(code) or f"Sprites 报错 {code or status}：{message}"[:300])


class Unreachable(RuntimeError):
    """没连上，或连上之后断了。请求可能已经生效，调用方不许当成没做过。"""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟跳转：跟了就会把令牌带到别的地址去。"""

    def redirect_request(self, *_a, **_k):
        return None


_open = urllib.request.build_opener(NoRedirect).open


def token() -> str:
    return os.environ.get("SPRITES_TOKEN", "").strip()


def _error(status: int, body) -> SpritesError:
    """接口有三种报错写法：error 是对象、error 是一句话加 code、只有 message。"""
    body = body if isinstance(body, dict) else {}
    err = body.get("error")
    if isinstance(err, dict):
        return SpritesError(status, str(err.get("code") or ""), str(err.get("message") or ""))
    return SpritesError(status, str(body.get("code") or ""), str(body.get("message") or err or ""))


def _loads(raw: bytes):
    try:
        return json.loads(raw)
    except ValueError:
        return None


def open_(method: str, path: str, body=None, timeout: float = 30):
    """发一个请求，返回还没读的响应。body 是 dict 就发 JSON，是 bytes 就原样发。"""
    if not token():
        raise SpritesError(401, "no_token", "没有访问令牌")
    raw = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(API + path, data=raw, method=method, headers={
        "Authorization": f"Bearer {token()}", "Sprites-Api-Version": VERSION,
        "Content-Type": "application/octet-stream" if isinstance(body, bytes) else "application/json"})
    try:
        return _open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        with exc:
            raise _error(exc.code, _loads(exc.read(65536))) from None
    except OSError as exc:   # URLError、超时、连接被掐都在里面
        raise Unreachable(f"连不上 Sprites：{getattr(exc, 'reason', exc)}"[:200]) from None


def call(method: str, path: str, body=None, timeout: float = 30):
    """普通请求，返回解析好的 JSON（没有正文是 None）。"""
    with open_(method, path, body, timeout) as r:
        try:
            return _loads(r.read())
        except OSError as exc:
            raise Unreachable(f"Sprites 的答复没收完：{exc}"[:200]) from None


def stream(method: str, path: str, body=None, timeout: float = 30):
    """逐行给出 NDJSON 事件。HTTP 200 之后也可能报错，见到 error 事件就抛。"""
    with open_(method, path, body, timeout) as r:
        try:
            for line in r:
                event = _loads(line)
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "error" or event.get("error"):
                    raise _error(200, event)
                yield event
        except OSError as exc:
            raise Unreachable(f"和 Sprites 的连接断了：{exc}"[:200]) from None


def sprite(name: str, tail: str = "") -> str:
    return f"/sprites/{urllib.parse.quote(name, safe='')}{tail}"


def same_rules(have, want) -> bool:
    """平台可能补上空字段，只比有值的；多一条少一条都不算同一份。"""
    def norm(rules):
        return sorted(json.dumps({k: v for k, v in r.items() if v}, sort_keys=True) for r in rules or [])
    return norm(have) == norm(want)


def drain(events, *want: str) -> dict | None:
    """把一个操作的进度流读完，返回最后一条（或指定类型里的那条）。报错在 stream 里就抛了。"""
    last = None
    for event in events:
        if not want or event.get("type") in want:
            last = event
    if want and last is None:
        raise RuntimeError("Sprites 没有说完就断了，结果不明")
    return last


def checkpoint(name: str, comment: str) -> str:
    """留一个检查点：整块盘。→ 它的编号。"""
    made = ""
    for event in stream("POST", sprite(name, "/checkpoint"), {"comment": comment.encode()[:500].decode(errors="ignore")}, timeout=180):
        found = re.search(r"ID:\s*(\S+)", str(event.get("data", "")))
        made = found[1] if found else made
    if not made:
        raise RuntimeError("Sprites 没有说留底的编号，不能确定留成了，先列一下看看")
    return made
