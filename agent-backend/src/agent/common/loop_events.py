"""统一事件日志（对照 OpenMausBot 的 assignment_events：追加式、每次状态变化一行）。

loop 的所有关键事件走这一个出口 emit()，格式见 loop.spec.yaml 的 loop_event：

    {"ts": 1766800000.12, "thread_id": "...", "kind": "tool_gated", "step": 3,
     "run_id": "...", "payload": {...}}

落点：托管 PG 的 loop_events 表（有 DATABASE_URL 时）+ 本地 JSONL 兜底
（AGENT_LOOP_EVENTS_FILE，默认 agent-backend/data/loop-events.jsonl）。
铁律（照搬 OpenMausBot I10「运行时从不向一轮里抛异常」）：emit 失败只留一行日志，
绝不影响 loop 本身；PG 不可达时只写 JSONL。

kind 全集（EVENT_KINDS）：
  run_started      一个 run 开始（用户消息预览 / 引擎 / loop 模式 / 配置的模型；resume = 审批后续跑）
  message          用户/助手消息（role + 预览 + 助手的 tool_calls 名）
  step             一次模型调用开始（step = langgraph superstep）
  tool_proposed    模型提出工具调用（工具名 + 参数预览）
  tool_gated       闸门裁决（action / verdict: allow|deny|ask / reason / level；跑命令的另有 env = 在哪一端）
  tool_executed    工具执行完（ok / 输出预览 / 字节数）；原始输出只在这里的预览里
  interrupted      run 被审批卡挡住
  resumed          被 resume
  compaction       历史折叠（tokens_before / first_kept_id / by）
  child_spawned    派出子对话（sub_id / task 预览 / wake）
  child_finished   子对话终态（sub_id / status / 回音是否已写入主对话时间线）
  amended          主对话中途补的话由子对话的下一回合带入（notes 几句 / text 最后一句的预览；记在子对话线程上）
  question_asked   子对话停下来问主对话（question；记在子对话线程上）
  question_answered 答复由子对话的下一回合带入（text 预览）
  parent_woken     同一轮派出的都齐了，唤醒主对话合成答复（children / run）
  dispatch_required  主对话一轮里动手次数用完，要求派单（budget）
  step_limit       步数上限临近/触发（remaining_steps）
  touched          真的动过 VM 或文件层（target: vm|host|cloud|fs / op / detail）；执行成功后才写，
                   给界面「架构状态」用，不算任务步骤
  compute_switched 这条对话的命令换到哪一端跑（to: microvm|cloud|hatch_cloud|sandbox）
  cut_off          机器断过一次，已接上（env / during: 命令跑到一半 or 两条命令之间 / command / apart 文件是不是在常开存储里 /
                   saved 这一轮存好了几个文件 / files / seconds 重新起来用了几秒 / error 没起来的原因）；给界面「架构状态」用
  lifecycle        开关机耗时（what: attach 要用到读到文件 | release 决定停到文件放掉 / scope: cell|vm / ms；thread_id 固定为 "-"）
  pace_switch      协调器切档（from / to / reason / conditions；thread_id 固定为 "-"）
  routine          例行任务跑完一次（outcome: succeeded|failed / trigger: schedule|manual|retry / attempt / wrote 写没写简报 /
                   summary / gave_up / error；thread_id 固定为 "-"）
  run_finished     终止（outcome: succeeded|failed|interrupted|cancelled|step_limit，带原因）
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
from pathlib import Path

NO_THREAD = "-"   # 不属于任何一条线程的事件（协调器切档、例行任务）
EVENT_KINDS = (
    "run_started", "message", "step", "tool_proposed", "tool_gated",
    "tool_executed", "interrupted", "resumed", "compaction",
    "child_spawned", "child_finished", "parent_woken", "amended", "question_asked", "question_answered", "dispatch_required", "step_limit", "run_finished",
    "pace_switch", "touched", "routine", "compute_switched", "lifecycle", "cut_off",
)

_FILE = Path(os.environ.get(
    "AGENT_LOOP_EVENTS_FILE",
    str(Path(__file__).resolve().parents[3] / "data" / "loop-events.jsonl")))

_log = logging.getLogger(__name__)
PG_RETRY_S = 30
_lock = threading.Lock()
_conn = None
_pg_dead_until = 0.0


def preview(value, limit: int = 240) -> str:
    """事件里放的永远是预览；完整内容在 checkpoint / 工具详情里。"""
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    s = s.replace("\n", " ⏎ ")
    return s if len(s) <= limit else s[:limit] + f"…(+{len(s) - limit}字)"


def _pg_insert(row: dict) -> bool:
    """PG 写入；连不上就退避 PG_RETRY_S 秒不再试，避免每个事件都卡一次连接超时。"""
    global _conn, _pg_dead_until
    url = os.environ.get("DATABASE_URL")
    if not url or time.time() < _pg_dead_until:
        return False
    try:
        from agent.common import db
        if _conn is None or _conn.closed:
            _conn = db.connect(autocommit=True, timeout=3, tries=1)
        _conn.execute(
            "insert into loop_events (ts, thread_id, kind, step, run_id, payload) "
            "values (to_timestamp(%s), %s, %s, %s, %s, %s::jsonb)",
            (row["ts"], row["thread_id"], row["kind"], row.get("step"),
             row.get("run_id"), json.dumps(row["payload"], ensure_ascii=False, default=str)))
        return True
    except Exception as exc:
        _pg_dead_until = time.time() + PG_RETRY_S
        _log.warning("事件写不进库，%d 秒内只写本地文件：%s", PG_RETRY_S, exc)
        broken, _conn = _conn, None
        if broken is not None:
            with contextlib.suppress(Exception):   # 本来就坏了，关不掉也无所谓
                broken.close()
        return False


def emit(kind: str, thread_id: str | None, /, step: int | None = None,
         run_id: str | None = None, **payload) -> dict | None:
    """写一条事件。返回写下的行（便于测试），任何失败返回 None，绝不抛。
    前两个只能按位置传：payload 里也会有叫 kind 的字段，否则重名，在进函数之前就抛错。"""
    try:
        if kind not in EVENT_KINDS:
            payload["_unknown_kind"] = kind
            kind = "message"
        row = {"ts": round(time.time(), 3), "thread_id": thread_id or NO_THREAD,
               "kind": kind, "payload": payload}
        if step is not None:
            row["step"] = step
        if run_id:
            row["run_id"] = str(run_id)
        with _lock:
            _pg_insert(row)
            _FILE.parent.mkdir(parents=True, exist_ok=True)
            with _FILE.open("a", encoding="utf-8") as f:
                # PG 那份的 owner_uid 由列默认值填；文件这份写在行里
                f.write(json.dumps({**row, "owner_uid": os.environ.get("AUTH_OWNER_UID")},
                                   ensure_ascii=False, default=str) + "\n")
        return row
    except Exception as exc:
        _log.warning("事件 %s 没记下：%s", kind, exc)
        return None


def asking_after(kind: str, payload: dict, asking: bool) -> bool:
    """纯函数：看到这条事件之后，run 是不是停着等人（审批卡，或向主对话提问）。
    挂在卡上的 run 平台也按正常结束记，只能看它最后一次闸门裁决是不是 ask。"""
    if kind == "tool_gated":
        return payload.get("verdict") == "ask"
    if kind == "question_asked":
        return True
    return False if kind in ("step", "tool_executed") else asking


def tail(thread_id: str | None = None, n: int = 50) -> list[dict]:
    """读 JSONL 末尾 n 条（可按 thread 过滤），供调试与测试用。"""
    try:
        rows = [json.loads(ln) for ln in _FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except Exception:
        return []
    if thread_id:
        rows = [r for r in rows if r.get("thread_id") == thread_id]
    return rows[-n:]
