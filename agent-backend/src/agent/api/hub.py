"""编排服务的业务接口（/hub/*）。这里只做 HTTP 转换，业务在各自的模块里；接口表见文件末尾的 ROUTES。"""
import asyncio
import hashlib
import json
import uuid

from sse_starlette.sse import EventSourceResponse
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from agent.api import arch_info, arch_status, debug_view, dispatch_info, files_api, storage_info, system_view
from agent.background import pace, routines
from agent.compute import computes
from agent.files import home_skills
from agent.nodes import engines
from agent.policy import approval_levels, deny_ledger, grants
from agent.threads import conversations, message_queue, stopping, task_progress, tasks

STREAM_POLL_S = 1.0
STREAM_PING_EVERY = 15   # 连续这么多轮没变化就发一次心跳，免得中间的代理断开连接


async def _json(fn, *args) -> JSONResponse:
    """在线程里跑一个同步的业务函数，结果直接当 JSON 返回。"""
    return JSONResponse(await asyncio.to_thread(fn, *args))


async def _json_or_404(fn, *args, missing: str = "not found") -> JSONResponse:
    out = await asyncio.to_thread(fn, *args)
    return JSONResponse(out) if out else JSONResponse({"error": missing}, status_code=404)


async def _json_with_status(fn, *args) -> JSONResponse:
    """业务函数自己给 HTTP 码：返回 (内容, 码)。"""
    out, code = await asyncio.to_thread(fn, *args)
    return JSONResponse(out, status_code=code)


# ------------------------------------------------------------------ 对话
async def list_conversations(req: Request):
    return await _json(conversations.list_conversations)


async def create_side(req: Request):
    try:
        body = await req.json()
    except Exception:   # 不带请求体也行，标题用默认的
        body = {}
    return await _json(conversations.create_side, body.get("title", ""))


async def ensure_conversation(req: Request):
    return await _json_or_404(conversations.ensure_conversation, req.path_params["tid"])


async def rename_conversation(req: Request):
    body = await req.json()
    return await _json_or_404(conversations.rename_conversation, req.path_params["tid"], body.get("title", ""))


async def delete_conversation(req: Request):
    try:
        deleted = await asyncio.to_thread(conversations.delete_conversation, req.path_params["tid"])
    except conversations.MainNotDeletable:
        return JSONResponse({"error": "主对话不可删除"}, status_code=409)
    return JSONResponse({"deleted": True} if deleted else {"error": "not found"},
                        status_code=200 if deleted else 404)


async def stop_reply(req: Request):
    body = await req.json()
    tid = req.path_params["tid"]
    out, code = await asyncio.to_thread(stopping.stop, tid, str(body.get("run_id", "")))
    if code == 200:   # 停下并收拾好了，轮到排着的
        await asyncio.to_thread(message_queue.pump, tid)
    return JSONResponse(out, status_code=code)


async def queue_message(req: Request):
    body = await req.json()
    try:
        message_id = str(uuid.UUID(str(body.get("id", ""))))
    except ValueError:
        return JSONResponse({"error": "消息没有编号"}, status_code=400)
    return await _json_with_status(message_queue.add, req.path_params["tid"], message_id,
                                   body.get("content"), body.get("context"))


async def cancel_queued(req: Request):
    return await _json_with_status(message_queue.cancel, req.path_params["tid"], str(req.path_params["mid"]))


async def message_debug(req: Request):
    return await _json_or_404(debug_view.message_debug, req.path_params["tid"], req.path_params["mid"],
                              missing="这条消息没有落进检查点，查不到运行记录")


# ------------------------------------------------------------------ 任务
async def list_tasks(req: Request):
    rows = await asyncio.to_thread(tasks.list_tasks, req.query_params.get("conversation", ""))
    return JSONResponse({"tasks": rows})


async def get_task_progress(req: Request):
    return await _json_or_404(task_progress.task_progress, req.path_params["id"])


async def list_task_events(req: Request):
    return JSONResponse({"events": await asyncio.to_thread(tasks.task_events, req.path_params["id"])})


async def decide_approval(req: Request):
    body = await req.json()
    return await _json_with_status(tasks.decide_task, req.path_params["id"],
                                   str(body.get("interrupt_id", "")), body.get("decision", ""),
                                   str(body.get("scope") or "once"))


def _task_snapshot() -> tuple[str, dict]:
    """(指纹, 完整快照)。指纹变了才推。"""
    rows, revs = tasks.list_tasks(""), conversations.revs()
    queues, running = message_queue.snapshot(), conversations.running()
    key = [(t["id"], t["status"], t["progress"], t["updated_at"]) for t in rows] + [
        sorted(revs.items()), running, [(tid, [(m["id"], m["run_id"]) for m in q]) for tid, q in queues.items()]]
    return hashlib.md5(json.dumps(key).encode()).hexdigest(), {
        "tasks": rows, "revs": revs, "queues": queues, "running": running}


async def stream_tasks(req: Request):
    async def events():
        last_digest, quiet_rounds = None, 0
        while not await req.is_disconnected():
            try:
                digest, snapshot = await asyncio.to_thread(_task_snapshot)
                if digest != last_digest:
                    last_digest = digest
                    yield {"event": "tasks", "data": json.dumps(snapshot)}
                else:
                    quiet_rounds += 1
                    if quiet_rounds % STREAM_PING_EVERY == 0:
                        yield {"event": "ping", "data": "{}"}
            except Exception as exc:   # 库暂时不可达：告知前端，下一轮再试
                yield {"event": "error", "data": json.dumps({"error": str(exc)[:200]})}
            await asyncio.sleep(STREAM_POLL_S)
    return EventSourceResponse(events(), headers={"Cache-Control": "no-cache"})


async def get_dispatch_info(req: Request):
    return JSONResponse(dispatch_info.info())


# ------------------------------------------------------------------ 设置页与架构面板
async def get_engine(req: Request):
    return JSONResponse({**engines.status(), "deny_fallback": deny_ledger.snapshot()})


async def get_pace(req: Request):
    return await _json(pace.read_state)


async def get_system(req: Request):
    return await _json(system_view.snapshot)


async def outside_mail(req: Request):
    return await _json_with_status(system_view.outside_mail, req.path_params["compute"])


async def get_logs(req: Request):
    return await _json(system_view.logs, req.query_params.get("source", ""))


async def change_connection(req: Request):
    try:
        body = await req.json()
    except ValueError:   # 邀请不用带内容
        body = {}
    return await _json_with_status(system_view.change_connection, req.path_params["id"], req.path_params["action"],
                                   body if isinstance(body, dict) else {})


async def approval_level(req: Request):
    try:
        if req.method == "GET":
            return await _json(approval_levels.snapshot)
        body = await req.json()
        return await _json(approval_levels.change, str(body.get("subject", "")), body.get("level"))
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


async def list_routines(req: Request):
    return JSONResponse({"routines": await asyncio.to_thread(routines.listing)})


async def manage_routine(req: Request):
    return await _json_with_status(routines.manage, req.path_params["name"], req.path_params["action"])


async def list_approvals(req: Request):
    return JSONResponse({"approvals": await asyncio.to_thread(grants.listing)})


async def revoke_approval(req: Request):
    revoked = await asyncio.to_thread(grants.revoke, req.path_params["id"])
    return JSONResponse({"revoked": revoked}, status_code=200 if revoked else 404)


async def get_arch(req: Request):
    return await _json(arch_status.arch_status, req.query_params.get("thread", ""))


async def get_arch_info(req: Request):
    return await _json(arch_info.info)


async def get_storage_info(req: Request):
    return await _json(storage_info.folders)


async def quiet_skills(req: Request):
    """「/」菜单里不唤醒机器的那一组。"""
    try:
        return JSONResponse({"skills": await asyncio.to_thread(home_skills.menu)})
    except RuntimeError as exc:
        return JSONResponse({"error": f"技能清单读不到：{exc}"[:200]}, status_code=502)


async def switch_compute(req: Request):
    body = await req.json()
    return await _json_with_status(computes.switch_by_owner, req.path_params["tid"], str(body.get("compute", "")))


async def sleep_vm(req: Request):
    return await _json_with_status(arch_status.hibernate)


async def wake_machine(req: Request):
    return await _json_with_status(arch_status.switch_machine, True)


async def sleep_machine(req: Request):
    return await _json_with_status(arch_status.switch_machine, False)


async def renew_machine(_req):
    return await _json_with_status(arch_status.renew_machine)


async def sleep_cloud(req: Request):
    return await _json_with_status(arch_status.sleep_cloud, req.path_params["compute"], req.query_params.get("thread", ""))


async def renew_cloud(req: Request):
    return await _json_with_status(arch_status.renew_cloud, req.path_params["compute"], req.query_params.get("thread", ""))


# 顺序有含义：/hub/tasks/stream 这类固定路径要排在同前缀的带参数路径之前
ROUTES = [
    # 主对话（没有就建）+ 定时任务的对话 + 所有侧聊
    Route("/hub/conversations", list_conversations, methods=["GET"]),
    # 新建空白侧聊 {title?}
    Route("/hub/conversations/side", create_side, methods=["POST"]),
    # 打开对话前确保编排服务里有这条线程（修 thread not found）
    Route("/hub/conversations/{tid}/ensure", ensure_conversation, methods=["POST"]),
    # 停下正在跑的那一轮 {run_id}；后台确认停了才回 stopped=true
    Route("/hub/conversations/{tid}/stop", stop_reply, methods=["POST"]),
    # 忙的时候发的消息排在这里 {id, content, context?}；没轮到前可以取消
    Route("/hub/conversations/{tid}/queue", queue_message, methods=["POST"]),
    Route("/hub/conversations/{tid}/queue/{mid:uuid}", cancel_queued, methods=["DELETE"]),
    # 这条消息所属一轮的真实运行记录，只读
    Route("/hub/conversations/{tid}/messages/{mid}/debug", message_debug, methods=["GET"]),
    # 第几步、当前在做什么、起止时间、步骤时间线
    Route("/hub/tasks/{id}/progress", get_task_progress, methods=["GET"]),
    # 改标题 {title}
    Route("/hub/conversations/{tid}", rename_conversation, methods=["PATCH"]),
    # 删侧聊；主对话不可删（409）
    Route("/hub/conversations/{tid}", delete_conversation, methods=["DELETE"]),
    # SSE：登记表、排着的消息、哪几条对话正在跑，一有变化就推完整快照
    Route("/hub/tasks/stream", stream_tasks, methods=["GET"]),
    # 批准 / 拒绝子对话挂着的审批卡 {interrupt_id, decision, scope}
    Route("/hub/tasks/{id}/approval", decide_approval, methods=["POST"]),
    # 该任务的状态流转
    Route("/hub/tasks/{id}/events", list_task_events, methods=["GET"]),
    # info 弹窗：子任务和主对话怎么通信，数字是现行值
    Route("/hub/tasks/info", get_dispatch_info, methods=["GET"]),
    # 任务登记表快照，可按 ?conversation= 筛
    Route("/hub/tasks", list_tasks, methods=["GET"]),
    # 当前引擎与拒收账本规模
    Route("/hub/engine", get_engine, methods=["GET"]),
    # 协调器的档位
    Route("/hub/pace", get_pace, methods=["GET"]),
    # 设置页的整套系统现状
    Route("/hub/system", get_system, methods=["GET"]),
    # 装在 Sprites 里那套 HatchOS 的收件箱和同伴信箱；会叫醒那台
    Route("/hub/mail/{compute}", outside_mail, methods=["GET"]),
    # 日志 ?source=backend / frontend / tunnel / 容器名
    Route("/hub/logs", get_logs, methods=["GET"]),
    # 和同伴助手的连接，action 是 invite / confirm {generation, code} / end、quarantine、restore {generation, version}
    Route("/hub/connections/{id}/{action}", change_connection, methods=["POST"]),
    # 审批等级 {subject, level}，level 为 null = 跟随默认
    Route("/hub/approval-levels", approval_level, methods=["GET", "POST"]),
    # 定时任务：开着没有、下次什么时候、最近几次；action 是 run / pause / resume
    Route("/hub/routines", list_routines, methods=["GET"]),
    Route("/hub/routines/{name}/{action}", manage_routine, methods=["POST"]),
    # 长期有效的批准（本对话内、以后都允许），撤销马上生效
    Route("/hub/approvals", list_approvals, methods=["GET"]),
    Route("/hub/approvals/{id:int}/revoke", revoke_approval, methods=["POST"]),
    # 这条对话的命令换到哪一端跑 {compute}；正在回复或等批准时 409
    Route("/hub/conversations/{tid}/compute", switch_compute, methods=["POST"]),
    # 架构状态：VM 睡醒 + 文件层连着没有（实况）+ ?thread= 那条对话用哪个算力端
    Route("/hub/arch", get_arch, methods=["GET"]),
    # info 弹窗：镜像、容器、端口、路径，现查容器
    Route("/hub/arch/info", get_arch_info, methods=["GET"]),
    Route("/hub/arch/storage", get_storage_info, methods=["GET"]),
    Route("/hub/skills/quiet", quiet_skills, methods=["GET"]),
    # 立刻让 VM 走正式休眠流程；有活在跑时 409
    Route("/hub/arch/vm/sleep", sleep_vm, methods=["POST"]),
    Route("/hub/arch/machine/wake", wake_machine, methods=["POST"]),
    Route("/hub/arch/machine/sleep", sleep_machine, methods=["POST"]),
    Route("/hub/arch/machine/renew", renew_machine, methods=["POST"]),
    # 外部服务上的机器，compute = cloud | microvm | hatch_cloud
    Route("/hub/arch/ends/{compute}/sleep", sleep_cloud, methods=["POST"]),
    # 换一台新的，接上同一个 ~
    Route("/hub/arch/ends/{compute}/renew", renew_cloud, methods=["POST"]),
]


def build_app(lifespan=None) -> Starlette:
    return Starlette(lifespan=lifespan, routes=ROUTES + files_api.ROUTES)
