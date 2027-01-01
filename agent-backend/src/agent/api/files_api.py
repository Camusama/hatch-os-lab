"""文件页面的 HTTP 接口：/hub/files/{area}/*。area = home（你的文件）| sandbox（HatchOS VM 的工作文件夹和脚本技能）| microvm（E2B）| cloud（Sprites）。

前两处只找存储服务，不叫醒机器；E2B、Sprites 的在机器上，看一眼也会叫醒它，也没有历史版本。改动都带着页面看到的那一版，对不上回 409，不覆盖。
"""
import asyncio
import json
import urllib.parse
from datetime import datetime

from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from agent.common import db
from agent.compute import cells
from agent.files import areas, file_points
from integrations.r2 import files_client
from integrations.r2.files_client import FilesError

CHUNK = 64 * 1024


def _handler(fn):
    """fn(哪一处, 请求里的参数, 路径里的编号)。文件服务说不行的，原话和状态码带给页面。"""
    async def run(req: Request):
        try:
            area = await asyncio.to_thread(_use, req.path_params["area"])
            given = await req.json() if req.method == "POST" else dict(req.query_params)
            return JSONResponse(await asyncio.to_thread(fn, area, given, req.path_params.get("id", "")))
        except FilesError as exc:
            return JSONResponse({"error": str(exc), "reason": exc.error}, status_code=exc.code)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
            return JSONResponse({"error": "请求格式不对"}, status_code=400)
    return run


def _use(name: str):
    db.current_uid.set(None)   # 鉴权中间件已确认是主人；叫醒机器要记一笔，只许后台身份写。只影响本次调用所在的上下文副本
    return areas.use(name)


def _keep(area, what: str) -> None:
    """页面动手之前先记一版，删错改错都找得回来。"""
    if area.keeps_versions:
        area.capture(f"在页面上{what} 之前")


def _write(area, d: dict, _id):
    path, content = str(d["path"]), str(d["content"])
    if d.get("new"):
        return area.write(path, content, new=True)
    expected = str(d["expected"])   # 页面改旧文件必须说明看到的是哪一版
    _keep(area, f"改 {path}")
    return area.write(path, content, expected=expected)


def _move(area, d: dict, _id):
    _keep(area, f"改名 {d['path']}")
    return area.move(str(d["path"]), str(d["to"]))


def _delete(area, d: dict, _id):
    _keep(area, f"删 {d['path']}")
    return area.delete(str(d["path"]), d.get("expected"), d.get("recursive") is True)


def restore(area, version_id: str) -> dict:
    """整棵退回那一版。用着它的机器要先睡下：不能在它跑着的时候把脚下的文件换掉。"""
    db.current_uid.set(None)   # 鉴权中间件已确认是主人；睡醒登记只许后台身份写。只影响本次调用所在的上下文副本
    with cells.files_let_go(next(name for name, a in files_client.AREAS.items() if a is area)):
        return area.restore_version(version_id)


async def download(req: Request):
    path = req.query_params.get("path", "")
    try:
        area = await asyncio.to_thread(_use, req.path_params["area"])
        got = await asyncio.to_thread(area.raw, path)
    except FilesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.code)

    def chunks():
        with got:
            while part := got.read(CHUNK):
                yield part
    # 一律当附件存下来：文件内容可能是沙箱里的程序写的，不能在本站的页面里打开
    name = urllib.parse.quote(path.rsplit("/", 1)[-1])
    return StreamingResponse(chunks(), media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{name}", "X-Content-Type-Options": "nosniff"})


async def points(req: Request):
    """对话要退回到 since 那一刻：当时的文件是哪一版，退回去会改动什么。"""
    q = req.query_params
    try:
        found = await asyncio.to_thread(file_points.changes_since, q["thread"], datetime.fromisoformat(q["since"]).isoformat())
    except (KeyError, ValueError):
        return JSONResponse({"error": "要带上 thread 和 since"}, status_code=400)
    return JSONResponse({"points": found})


def _versions_of(area):
    if not area.keeps_versions:
        raise FilesError(404, "这一处没有历史版本，要退回去用留底")
    return area


AT = "/hub/files/{area}"
ROUTES = [
    # 对话退回时用：?thread=&since=
    Route("/hub/files/points", points, methods=["GET"]),
    # 看：目录 ?path=、一个文件 ?path=（内容 + 是哪一版）、整份下载 ?path=
    Route(AT + "/list", _handler(lambda a, q, _: a.list_dir(q.get("path", ""))), methods=["GET"]),
    Route(AT + "/file", _handler(lambda a, q, _: a.read(q.get("path", ""))), methods=["GET"]),
    Route(AT + "/raw", download, methods=["GET"]),
    # 改：{path, content, new | expected}、{path}、{path, to}、{path, expected?, recursive?}
    Route(AT + "/write", _handler(_write), methods=["POST"]),
    Route(AT + "/mkdir", _handler(lambda a, d, _: a.make_dir(str(d["path"]))), methods=["POST"]),
    Route(AT + "/move", _handler(_move), methods=["POST"]),
    Route(AT + "/delete", _handler(_delete), methods=["POST"]),
    # 历史版本：列、退回那一版会改动什么、退回
    Route(AT + "/versions", _handler(lambda a, *_: {"versions": _versions_of(a).versions()}), methods=["GET"]),
    Route(AT + "/versions/{id}", _handler(lambda a, _, v: _versions_of(a).compare(v)), methods=["GET"]),
    Route(AT + "/versions/{id}/restore", _handler(lambda a, _, v: restore(_versions_of(a), v)), methods=["POST"]),
]
