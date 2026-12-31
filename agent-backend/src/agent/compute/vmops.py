"""动 VM 的唯一入口：provider 之上固定多走一步「授权 + 审计」，换哪个后端都一样。

顺序：认出目标 → 授权（范围 + 调用方等级 + 批文）→ 记审计 → 交给 provider。
授权查不到或审计写不进就不执行。本地后端执行时还会再过 sentinel，那是执行面自己的一道，
不能是唯一的一道：云端后端不经过它。
返回值统一是字典，带 error 就是没成。
"""
import contextlib
import logging

from agent.common import db, runctx
from agent.compute import cells, providers, recovery
from agent.files import file_points
from agent.policy import approval, grants
from integrations.r2 import files_client

_log = logging.getLogger(__name__)
CALLER = "main-agent"


def locate(env: str):
    """env（main、fork-<id>，或算力端 cloud / microvm）→ (provider, 该 provider 认得的 cell 句柄)。句柄不透明，只原样传回去。"""
    if not env.startswith("fork-"):
        return providers.machine_of(env)
    with db.connect() as c:
        row = c.execute("select container from forks where id=%s and status='running'", (env,)).fetchone()
    if not row:
        raise LookupError(f"环境 {env} 不存在或已删除")
    return providers.by_handle(row[0]), row[0]


def content_of(action: str, payload: dict, env: str = "main") -> str:
    """送审和核对批文用的原文。不在 HatchOS VM 里做的一律写明在哪一端：那边批过的复制、恢复，到别的端要重新批。
    （approval.py 与 sentinel 是同一份，外部服务不经过 sentinel，所以这一条加在这里。）"""
    text = approval.action_content(action, payload, env)
    return text if env not in providers.CLOUD or text.startswith("[env=") else f"[env={env}] {text}"


def _authorize(backend: str, action: str, env: str, payload: dict) -> str | None:
    """放行返回 None，否则返回原因。裁决与审计在同一次连接里做完。"""
    sha = approval.digest(content_of(action, payload, env))
    try:
        with db.connect() as c:
            allowed = [r[0] for r in c.execute(
                "select target from grants where caller=%s and action='allowed_action'", (CALLER,)).fetchall()]
            levels = dict(c.execute("select subject, level from approval_levels where subject = any(%s)",
                                    (["default", f"caller:{CALLER}"],)).fetchall())
            level = levels.get(f"caller:{CALLER}", levels.get("default", approval.DEFAULT_LEVEL))
            verdict, reason = approval.decide_call(level, allowed, action)
            if verdict == "ask":
                ok = grants.spend(c, runctx.approval_id(), sha, "executor")
                verdict, reason = approval.decide_call(level, allowed, action, ok)
            c.execute("insert into vm_audit (caller, action, env, backend, level, verdict, reason, content_sha256, "
                      "thread_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (CALLER, action, env, backend, level, verdict, reason, sha, runctx.thread_id() or None))
    except Exception as exc:
        _log.warning("VM 操作 %s 的授权或审计没做成，不执行：%s", action, exc)
        return "后台暂时查不到权限或记不了审计，为安全起见没有执行"
    if verdict == "allow":
        return None
    return {"scope": f"{action} 不在允许范围内", "sealed": "这个调用方被整个封住了"}.get(
        reason, f"{action} 没有得到批准")


def files_apart(env: str) -> bool:
    """这台机器的文件在常开的存储服务那边：只看、只改文件不用叫醒它。认不出目标的当不是。"""
    try:
        provider, cell = locate(env)
        return provider.files_apart(cell)
    except Exception as exc:
        _log.debug("认不出 %s 归哪个后端：%s", env, exc)
        return False


def _call(action: str, env: str, payload: dict, fn, changes_files: bool = False) -> dict:
    try:
        provider, cell = locate(env)
    except Exception as exc:
        return {"error": str(exc)[:300]}
    refused = _authorize(provider.name, action, env, payload)
    if refused:
        return {"error": refused, "refused": True}
    if changes_files and provider.files_apart(cell):
        file_points.before_change(provider.files_area(cell))
    try:
        return fn(provider, cell)
    except Exception as exc:
        return {"error": str(exc)[:300]}


def execute(env: str, cmd: str, session: str | None, timeout: int = approval.COMMAND_DEFAULT_S, **live) -> dict:
    """live：run_id 和 tell，见 integrations/provider.py 的 exec。"""
    asked = {"cmd": cmd, "timeout": timeout}
    limit = approval.command_timeout(asked)
    return _call("sandbox_exec", env, asked,
                 lambda p, c: recovery.carry_on(env, p, c, p.exec(c, cmd, session=session, timeout=limit, **live), cmd), changes_files=True)


def skills(env: str = "main") -> dict:
    return _call("sandbox_skills", env, {}, lambda p, c: {"skills": p.skills(c)})


def save_skill(name: str, content: str, env: str = "main") -> dict:
    return _call("sandbox_skill_save", env, {"name": name, "content": content},
                 lambda p, c: p.save_skill(c, name, content), changes_files=True)


def stop_command(env: str, run_id: str) -> dict:
    """停掉一条正在跑的命令。{"stopped": 是不是真停了}"""
    return _call("sandbox_stop", env, {"run_id": run_id}, lambda p, c: {"stopped": p.stop_command(c, run_id)})


def run_skill(env: str, name: str, args: str, **live) -> dict:
    return _call("sandbox_skill_run", env, {"name": name, "args": args},
                 lambda p, c: recovery.carry_on(env, p, c, p.run_skill(c, name, args, **live), f"{name} {args}".strip()), changes_files=True)


def checkpoints(env: str = "main") -> dict:
    return _call("sandbox_checkpoint_list", env, {}, lambda p, c: {"checkpoints": p.list_checkpoints(c)})


def checkpoint(name: str, env: str = "main") -> dict:
    return _call("sandbox_checkpoint_create", env, {"name": name}, lambda p, c: p.checkpoint(c, name))


def restore(checkpoint_id: str, env: str = "main") -> dict:
    def swap(p, c):
        with cells.held_asleep(c) if p.files_apart(c) and p.local_resources else contextlib.nullcontext():
            return p.restore(c, checkpoint_id)
    return _call("sandbox_checkpoint_restore", env, {"checkpoint_id": checkpoint_id}, swap, changes_files=True)


def restore_home(checkpoint_id: str) -> dict:
    """家目录恢复旧存档：不动任何机器，但会冲掉现有文件，所以授权和审计一样不少。"""
    refused = _authorize("files", "home_checkpoint_restore", "main", {"checkpoint_id": checkpoint_id})
    if refused:
        return {"error": refused, "refused": True}
    file_points.before_change("home")
    try:
        return files_client.home.restore_checkpoint(checkpoint_id)
    except files_client.FilesError as exc:
        return {"error": str(exc)}


def fork(handle: str, name: str, from_checkpoint: str, env: str = "main") -> dict:
    """按事先登记好的句柄把 env 那台机器（main 是 HatchOS VM，cloud / microvm 是那一端的）复制一台。"""
    return _call("vm_fork", env, {"name": name, "checkpoint": from_checkpoint},
                 lambda p, c: {"forked": p.fork(c, handle, from_checkpoint)})


def drop_fork(fork_id: str, handle: str) -> dict:
    refused = _authorize(providers.by_handle(handle).name, "vm_fork_drop", fork_id, {"fork_id": fork_id})
    if refused:
        return {"error": refused, "refused": True}
    return destroy(handle)


def destroy(handle: str) -> dict:
    """只拆机器，不再授权：给「建到一半失败」的清理用。"""
    try:
        providers.by_handle(handle).destroy_fork(handle)
        return {}
    except Exception as exc:
        return {"error": str(exc)[:300]}


