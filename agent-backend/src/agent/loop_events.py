"""统一事件日志（对照 OpenMausBot 的 assignment_events：追加式、每次状态变化一行）。

loop 的所有关键事件走这一个出口 emit()，格式见 loop.spec.yaml 的 loop_event：

    {"ts": 1766800000.12, "thread_id": "...", "kind": "tool_gated", "step": 3,
     "run_id": "...", "payload": {...}}

落点：托管 PG 的 loop_events 表（有 DATABASE_URL 时）+ 本地 JSONL 兜底
（AGENT_LOOP_EVENTS_FILE，默认 agent-backend/data/loop-events.jsonl）。
铁律（照搬 OpenMausBot I10「运行时从不向一轮里抛异常」）：emit 任何失败都吞掉，
绝不影响 loop 本身；PG 不可达时只写 JSONL。

kind 全集（EVENT_KINDS）：
  run_started      一个 run 开始（用户消息预览 / 引擎 / loop 模式 / 配置的模型；resume = 审批后续跑）
  message          用户/助手消息（role + 预览 + 助手的 tool_calls 名）
  step             一次模型调用开始（step = langgraph superstep）
  tool_proposed    模型提出工具调用（工具名 + 参数预览）
  tool_gated       闸门裁决（action / verdict: allow|deny|ask / reason / level）
  tool_executed    工具执行完（ok / 输出预览 / 字节数）；原始输出只在这里的预览里
  interrupted      run 被审批卡挡住
  resumed          被 resume
  compaction       历史折叠（tokens_before / first_kept_id / by）
  child_spawned    派出子对话（sub_id / task 预览 / wake）
  child_finished   子对话终态（sub_id / status / 回音是否已写入主对话时间线）
  step_limit       步数上限临近/触发（remaining_steps）
  touched          真的动过 VM 或文件层（target: vm|fs / op / detail）；执行成功后才写，
                   给界面「架构状态」用，不算任务步骤
  pace_switch      协调器切档（from / to / reason / conditions；thread_id 固定为 "-"）
  routine          例行任务跑完一次（outcome: succeeded|failed / attempt / gave_up / error；thread_id 固定为 "-"）
  run_finished     终止（outcome: succeeded|failed|interrupted|step_limit，带原因）
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

EVENT_KINDS = (
    "run_started", "message", "step", "tool_proposed", "tool_gated",
    "tool_executed", "interrupted", "resumed", "compaction",
    "child_spawned", "child_finished", "parent_woken", "dispatch_required", "step_limit", "run_finished",
    "pace_switch", "touched", "routine",
)

_FILE = Path(os.environ.get(
    "AGENT_LOOP_EVENTS_FILE",
    str(Path(__file__).resolve().parents[2] / "data" / "loop-events.jsonl")))

_SCHEMA = """
create table if not exists loop_events (
  id bigserial primary key,
  ts timestamptz not null default now(),
  thread_id text not null,
  kind text not null,
  step integer,
  run_id text,
  payload jsonb not null default '{}'::jsonb
);
create index if not exists loop_events_thread on loop_events (thread_id, id);
create index if not exists loop_events_touched on loop_events ((payload->>'target'), id) where kind = 'touched';
"""

_lock = threading.Lock()
_conn = None
_schema_ok = False
_pg_dead_until = 0.0


def preview(value, limit: int = 240) -> str:
    """事件里放的永远是预览；完整内容在 checkpoint / 工具详情里。"""
    s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    s = s.replace("\n", " ⏎ ")
    return s if len(s) <= limit else s[:limit] + f"…(+{len(s) - limit}字)"


def _pg_insert(row: dict) -> bool:
    """PG 写入；连不上就退避 30 秒不再试，避免每个事件都卡一次连接超时。"""
    global _conn, _schema_ok, _pg_dead_until
    url = os.environ.get("DATABASE_URL")
    if not url or time.time() < _pg_dead_until:
        return False
    try:
        from agent import db
        if _conn is None or _conn.closed:
            _conn = db.connect(autocommit=True, timeout=3, tries=1)
            _schema_ok = False
        if not _schema_ok:
            for stmt in _SCHEMA.split(";"):
                if stmt.strip():
                    _conn.execute(stmt)
            _schema_ok = True
        _conn.execute(
            "insert into loop_events (ts, thread_id, kind, step, run_id, payload) "
            "values (to_timestamp(%s), %s, %s, %s, %s, %s::jsonb)",
            (row["ts"], row["thread_id"], row["kind"], row.get("step"),
             row.get("run_id"), json.dumps(row["payload"], ensure_ascii=False, default=str)))
        return True
    except Exception:
        _pg_dead_until = time.time() + 30
        try:
            if _conn is not None:
                _conn.close()
        except Exception:
            pass
        _conn = None
        return False


def emit(kind: str, thread_id: str | None, step: int | None = None,
         run_id: str | None = None, **payload) -> dict | None:
    """写一条事件。返回写下的行（便于测试），任何失败返回 None，绝不抛。"""
    try:
        if kind not in EVENT_KINDS:
            payload["_unknown_kind"] = kind
            kind = "message"
        row = {"ts": round(time.time(), 3), "thread_id": thread_id or "-",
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
    except Exception:
        return None


def asking_after(kind: str, payload: dict, asking: bool) -> bool:
    """纯函数：看到这条事件之后，run 是不是停在审批卡上。
    挂在卡上的 run 平台也按正常结束记，只能看它最后一次闸门裁决是不是 ask。"""
    if kind == "tool_gated":
        return payload.get("verdict") == "ask"
    return False if kind in ("step", "tool_executed") else asking


def tail(thread_id: str | None = None, n: int = 50) -> list[dict]:
    """读 JSONL 末尾 n 条（可按 thread 过滤），供调试与测试用。"""
    try:
        rows = [json.loads(l) for l in _FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
    except Exception:
        return []
    if thread_id:
        rows = [r for r in rows if r.get("thread_id") == thread_id]
    return rows[-n:]
