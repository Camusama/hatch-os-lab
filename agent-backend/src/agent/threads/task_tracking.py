"""给同步工具（问同伴、复制 VM）自动登记任务：开始记一行，返回后按「事办成没有」落终态。"""
import functools
import hashlib
import logging

from agent.common import runctx
from agent.policy import deny_ledger
from agent.threads import tasks

_log = logging.getLogger(__name__)


def outcome(text: str, succeeded) -> tuple[str, str, str]:
    """工具返回了 ≠ 事办成了。返回 (状态, 流转备注, 面板上显示的结果)。
    succeeded(text) 由各工具自己给出；结构化拒绝一律不算完成。
    以前是在开头 24 个字里找「失败 / 拒绝」等字样、找不到就算完成，
    「{"denied": true…}」和「fork 被拒」都漏了过去。"""
    d = deny_ledger.parse_denied(text)
    if d:
        return "failed", "被拒绝，没有执行", deny_ledger.plain(d)
    return ("done", "完成", text) if succeeded(text) else ("failed", "失败", text)


def _register(kind: str, title: str) -> str:
    """登记一行，返回任务编号。同一对话里同种类、同标题的审批恢复重跑时续用原行。"""
    conversation = runctx.thread_id()
    key = hashlib.sha256(f"{conversation}|{kind}|{title}".encode()).hexdigest()[:24]
    return tasks.task_start(kind, title, conversation, waiting_key=key)


def _finish_raised(task_id: str, exc: BaseException) -> None:
    if type(exc).__name__ == "GraphInterrupt":
        tasks.task_update(task_id, "waiting_user", "等用户审批")
    else:
        tasks.task_update(task_id, "failed", "工具异常", result=str(exc)[:500])


def _finish_returned(task_id: str, out, succeeded) -> None:
    status, note, shown = outcome(out if isinstance(out, str) else str(out), succeeded)
    tasks.task_update(task_id, status, note, result=shown)


def _best_effort(fn, *args):
    """登记出错不影响工具本身，只留日志。"""
    try:
        return fn(*args)
    except Exception as exc:
        _log.warning("任务登记没写成：%s: %s", type(exc).__name__, exc)
        return None


def tracked(kind: str, title_fn, succeeded):
    """装饰器：进入 working，返回后按 succeeded 判 done / failed，停在审批卡上 waiting_user，其它异常 failed。"""
    def deco(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            task_id = _best_effort(lambda: _register(kind, title_fn(*args, **kwargs)))
            try:
                out = fn(*args, **kwargs)
            except BaseException as exc:
                if task_id:
                    _best_effort(_finish_raised, task_id, exc)
                raise
            if task_id:
                _best_effort(_finish_returned, task_id, out, succeeded)
            return out
        return inner
    return deco
