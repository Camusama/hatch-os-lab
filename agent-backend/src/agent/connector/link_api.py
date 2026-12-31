"""连接器的 HTTP 接口：/link/* 给连接器（主动连出来，长轮询），/hub/connector* 给主人的设置页。

/link/* 只认连接器自己的口令，auth.py 验过后把身份放在 scope["link_node"]；配对那一条只认一次性配对码。
配对撤销之后，它的口令除了「你已被撤销」什么也问不到。
"""
import asyncio
import json
import time

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from agent.common import db
from agent.compute import vmprovider
from agent.connector import link_rules as rules, links

LOOK_S = 0.5
UNPAIRED = {"event": "link.unpaired"}


class TooLarge(Exception):
    """单条消息超过上限。"""


async def _message(req: Request) -> dict:
    body = b""
    async for part in req.stream():
        body += part
        if len(body) > rules.MAX_MESSAGE_BYTES:
            raise TooLarge
    data = json.loads(body or b"{}")
    if not isinstance(data, dict):
        raise ValueError("要一个 JSON 对象")
    return data


def _link(handler):
    """连接器的接口共用：读消息、挡掉过大的和已撤销的。"""
    async def run(req: Request):
        node_id, paired = req.scope["link_node"]
        if not paired:
            return JSONResponse(UNPAIRED)
        try:
            return JSONResponse(await handler(node_id, await _message(req)))
        except TooLarge:
            return JSONResponse({"error": "单条消息不能超过 256 KB"}, status_code=413)
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({"error": f"消息格式不对：{type(exc).__name__}"}, status_code=400)
    return run


async def pair(req: Request):
    try:
        data = await _message(req)
        token = await asyncio.to_thread(links.pair, str(data["code"]), str(data["node_id"])[:80], str(data["display_name"]))
    except links.Refused as exc:
        return JSONResponse({"error": str(exc)}, status_code=403)
    except (TooLarge, ValueError, KeyError) as exc:
        return JSONResponse({"error": f"消息格式不对：{type(exc).__name__}"}, status_code=400)
    return JSONResponse({"token": token})


@_link
async def register(node_id: str, msg: dict):
    await asyncio.to_thread(links.register, node_id, msg["params"])
    return {"id": msg.get("id"), "ok": True}


def _wait_for_work(node_id: str, free: int) -> dict:
    deadline = time.monotonic() + (rules.POLL_S if free else 1)   # 占满时很快回去，让它空出位置就来领
    with db.connect(autocommit=True) as c:
        while True:
            messages = links.take(c, node_id, free)
            if messages is None:
                return UNPAIRED
            if messages or time.monotonic() > deadline:
                return {"messages": messages}
            time.sleep(LOOK_S)


@_link
async def poll(node_id: str, msg: dict):
    return await asyncio.to_thread(_wait_for_work, node_id, int(msg["free"]))


@_link
async def start(node_id: str, msg: dict):
    why = await asyncio.to_thread(links.start, node_id, str(msg["id"]), str(msg["sha256"]))
    return {"ok": not why, "error": why}


@_link
async def result(node_id: str, msg: dict):
    payload, error = msg.get("payload"), msg.get("error")
    recorded = await asyncio.to_thread(links.finish, node_id, str(msg["id"]), msg["ok"] is True, payload,
                                       None if error is None else str(error)[:2000])
    return {"ok": True, "recorded": recorded}


# ------------------------------------------------------------------ 设置页
async def overview(_req: Request):
    return JSONResponse(await asyncio.to_thread(links.overview))


async def new_code(_req: Request):
    if db.current_uid.get() is None:   # 本栈自己的进程不能替主人配对
        return JSONResponse({"error": "只有你本人登录后才能配对"}, status_code=403)
    try:
        return JSONResponse(await asyncio.to_thread(links.new_code))
    except links.Refused as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)


async def revoke(_req: Request):
    return JSONResponse({"revoked": await asyncio.to_thread(links.revoke)})


def _health() -> tuple[dict, int]:
    try:
        provider, cell = vmprovider.compute_target("host")
        return provider.probe(cell), 200
    except (RuntimeError, links.Refused) as exc:
        return {"error": str(exc)}, 409


async def health(_req: Request):
    out, code = await asyncio.to_thread(_health)
    return JSONResponse(out, status_code=code)


ROUTES = [
    # 一次性配对码 {code, node_id, display_name} → {token}
    Route("/link/pair", pair, methods=["POST"]),
    # link.register：平台、版本、命令清单、还在跑的编号
    Route("/link/register", register, methods=["POST"]),
    # 长轮询领命令 {free}：link.invoke 若干条，或 link.unpaired
    Route("/link/poll", poll, methods=["POST"]),
    # 动手前最后核对 {id, sha256}：批文与配对都有效才 ok
    Route("/link/start", start, methods=["POST"]),
    # link.result {id, ok, payload | error}
    Route("/link/result", result, methods=["POST"]),
    # 设置页：配对的是哪台、在不在线、最近的命令与审计
    Route("/hub/connector", overview, methods=["GET"]),
    Route("/hub/connector/code", new_code, methods=["POST"]),
    Route("/hub/connector/revoke", revoke, methods=["POST"]),
    # 让连接器报一次这台电脑的状况（device.health）
    Route("/hub/connector/health", health, methods=["POST"]),
]
