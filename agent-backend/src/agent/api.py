"""编排服务的业务接口（/hub/*）。这里只做 HTTP 转换，业务在各自的模块里。

  GET  /hub/conversations            主对话（没有就建）+ 定时任务的对话 + 所有侧聊
  POST /hub/conversations/side       新建空白侧聊 {title?}（branch 参数已废弃、被忽略）
  PATCH /hub/conversations/{tid}     改标题
  DELETE /hub/conversations/{tid}    删侧聊；主对话不可删（409）。语义见 delete_conversation
  GET  /hub/tasks[?conversation=]    任务登记表快照
  GET  /hub/tasks/{id}/events        该任务的状态流转
  GET  /hub/tasks/{id}/progress      该任务的真实进度（第几步/当前在做什么/起止时间/步骤时间线）
  POST /hub/conversations/{tid}/ensure  打开对话前确保编排服务里有这条线程（修 thread not found）
  GET  /hub/conversations/{tid}/messages/{mid}/debug  该消息所属一轮的真实运行记录（只读，见 debug_view.py）
  POST /hub/tasks/{id}/approval      批准 / 拒绝子对话挂着的审批卡 {interrupt_id, decision}
  GET  /hub/system                   设置页的整套系统现状（见 system_view.py）
  GET  /hub/logs?source=             日志：backend / frontend / tunnel / 容器名
  POST /hub/connections/{id}/{quarantine|restore}  断开 / 恢复和同伴助手的连接
  GET|POST /hub/approval-levels      审批等级 {subject, level}，level 为 null = 跟随默认
  GET  /hub/arch                     架构状态：VM 睡醒 + 文件层连着没有（实况，见 cells.py）
  GET  /hub/arch/info                info 弹窗：镜像、容器、端口、路径，现查容器（见 archinfo.py）
  POST /hub/arch/vm/sleep            立刻让 VM 走正式休眠流程；有活在跑时 409
  GET  /hub/tasks/stream             SSE：登记表一有变化就推完整快照
"""
import asyncio
import hashlib
import json

from sse_starlette.sse import EventSourceResponse
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from agent import (approval_levels, archinfo, cells, conversations as convs, debug_view, deny_ledger, engines,
                   pace, system_view, tasks as tasks_)


def build_app(lifespan=None):

    async def _run(fn, *a):
        return await asyncio.to_thread(fn, *a)

    async def conversations(req: Request):
        return JSONResponse(await _run(convs.list_conversations))

    async def side(req: Request):
        try:
            body = await req.json()
        except Exception:
            body = {}
        out = await _run(convs.create_side, body.get("title", ""))
        return JSONResponse(out)

    async def delete(req: Request):
        try:
            ok = await _run(convs.delete_conversation, req.path_params["tid"])
        except convs.MainNotDeletable:
            return JSONResponse({"error": "主对话不可删除"}, status_code=409)
        return JSONResponse({"deleted": True} if ok else {"error": "not found"},
                            status_code=200 if ok else 404)

    async def rename(req: Request):
        body = await req.json()
        out = await _run(convs.rename_conversation, req.path_params["tid"],
                         body.get("title", ""))
        return JSONResponse(out or {"error": "not found"}, status_code=200 if out else 404)

    async def ensure(req: Request):
        out = await _run(convs.ensure_conversation, req.path_params["tid"])
        return JSONResponse(out or {"error": "not found"}, status_code=200 if out else 404)

    async def debug(req: Request):
        out = await _run(debug_view.message_debug, req.path_params["tid"], req.path_params["mid"])
        return JSONResponse(out or {"error": "这条消息没有落进检查点，查不到运行记录"},
                            status_code=200 if out else 404)

    async def progress(req: Request):
        out = await _run(tasks_.task_progress, req.path_params["id"])
        return JSONResponse(out or {"error": "not found"}, status_code=200 if out else 404)

    async def tasks(req: Request):
        conv = req.query_params.get("conversation", "")
        return JSONResponse({"tasks": await _run(tasks_.list_tasks, conv)})

    async def approval(req: Request):
        body = await req.json()
        out, code = await _run(tasks_.decide_task, req.path_params["id"],
                               str(body.get("interrupt_id", "")), body.get("decision", ""))
        return JSONResponse(out, status_code=code)

    async def events(req: Request):
        return JSONResponse({"events": await _run(tasks_.task_events, req.path_params["id"])})

    async def engine(req: Request):
        return JSONResponse({**engines.status(), "deny_fallback": deny_ledger.snapshot()})

    async def pace_state(req: Request):
        return JSONResponse(await _run(pace.read_state))

    async def arch(req: Request):
        return JSONResponse(await _run(cells.arch_status))

    async def arch_info(req: Request):
        return JSONResponse(await _run(archinfo.info))

    async def system(req: Request):
        return JSONResponse(await _run(system_view.snapshot))

    async def logs(req: Request):
        return JSONResponse(await _run(system_view.logs, req.query_params.get("source", "")))

    async def connection(req: Request):
        out, code = await _run(system_view.switch_connection, req.path_params["id"], req.path_params["action"])
        return JSONResponse(out, status_code=code)

    async def levels(req: Request):
        try:
            if req.method == "GET":
                return JSONResponse(await _run(approval_levels.snapshot))
            body = await req.json()
            return JSONResponse(await _run(approval_levels.change, str(body.get("subject", "")), body.get("level")))
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def vm_sleep(req: Request):
        out, code = await _run(cells.hibernate)
        return JSONResponse(out, status_code=code)

    async def stream(req: Request):
        async def gen():
            last = None
            beat = 0
            while True:
                if await req.is_disconnected():
                    return
                try:
                    snap = await _run(tasks_.list_tasks, "")
                    rv = await _run(convs.revs)
                    digest = hashlib.md5(json.dumps(
                        [(t["id"], t["status"], t["progress"], t["updated_at"])
                         for t in snap] + [sorted(rv.items())]).encode()).hexdigest()
                    if digest != last:
                        last = digest
                        yield {"event": "tasks", "data": json.dumps({"tasks": snap, "revs": rv})}
                    else:
                        beat += 1
                        if beat % 15 == 0:
                            yield {"event": "ping", "data": "{}"}
                except Exception as e:  # 库暂时不可达：告知前端，下一轮再试
                    yield {"event": "error", "data": json.dumps({"error": str(e)[:200]})}
                await asyncio.sleep(1.0)
        return EventSourceResponse(gen(), headers={"Cache-Control": "no-cache"})

    return Starlette(lifespan=lifespan, routes=[
        Route("/hub/conversations", conversations, methods=["GET"]),
        Route("/hub/conversations/side", side, methods=["POST"]),
        Route("/hub/conversations/{tid}/ensure", ensure, methods=["POST"]),
        Route("/hub/conversations/{tid}/messages/{mid}/debug", debug, methods=["GET"]),
        Route("/hub/tasks/{id}/progress", progress, methods=["GET"]),
        Route("/hub/conversations/{tid}", rename, methods=["PATCH"]),
        Route("/hub/conversations/{tid}", delete, methods=["DELETE"]),
        Route("/hub/tasks/stream", stream, methods=["GET"]),
        Route("/hub/tasks/{id}/approval", approval, methods=["POST"]),
        Route("/hub/tasks/{id}/events", events, methods=["GET"]),
        Route("/hub/tasks", tasks, methods=["GET"]),
        Route("/hub/engine", engine, methods=["GET"]),
        Route("/hub/pace", pace_state, methods=["GET"]),
        Route("/hub/system", system, methods=["GET"]),
        Route("/hub/logs", logs, methods=["GET"]),
        Route("/hub/connections/{id}/{action}", connection, methods=["POST"]),
        Route("/hub/approval-levels", levels, methods=["GET", "POST"]),
        Route("/hub/arch", arch, methods=["GET"]),
        Route("/hub/arch/info", arch_info, methods=["GET"]),
        Route("/hub/arch/vm/sleep", vm_sleep, methods=["POST"]),
    ])
