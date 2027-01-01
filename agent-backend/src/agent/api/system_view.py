"""设置页要看的整套系统现状（GET /hub/system）、日志（GET /hub/logs）、同伴连接的开关与邀请。

每个来源各取各的，取不到就是 None，界面照实显示「暂时读不到」，不连累别的。
只看不动：VM 睡着时这里不会叫醒它。安全盒不在这里：它的管理口令只在前端服务端手里。
"""
import json
import logging
import os
import pathlib
import re
import urllib.error
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from agent.common import db, lg_store
from agent.compute import hatch, machine
from integrations import lg_client
from integrations.hatchos import containers, controlplane_client, docker_cli, edge_client

_log = logging.getLogger(__name__)
LOG_LINES = 150
# 宿主机进程的日志：四个编排副本各写一份，合起来看才是「助手后台」
_LOG_DIR = pathlib.Path(os.environ.get("HATCH_LOG_DIR", "/tmp"))
LOG_FILES = {"backend": [f"langgraph-rep{i}.log" for i in range(4)],
             "frontend": ["chat-ui.log"], "tunnel": ["cloudflared-replica.log"]}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?")


def _edge(path: str, key: str | None = None, main_agent: bool = False):
    """问 edge 一条只读接口；报错给 None，key 是只取哪个字段。"""
    r = edge_client.request(path, None, main_agent=main_agent, method="GET", timeout=5, look=True)
    if "error" in r:
        return None
    return r.get(key) if key else r


def _checkpoints() -> dict:
    with db.connect(autocommit=True) as c:
        titles = dict(c.execute("select thread_id, title from conversations").fetchall())
        kinds = dict(c.execute("select thread_id, kind from conversations").fetchall())
        kinds |= {t: "routine" for (t,) in c.execute(
            "select brief_thread_id from routines where brief_thread_id is not null").fetchall()}
        subs = {t for (t,) in c.execute("select child_thread_id from subconversations "
                                        "union select thread_id from teammates").fetchall()}
        ids, n = lg_store.thread_ids(c), lg_store.total(c)
    return {"count": n, "threads": [
        {"id": t, "title": titles.get(t), "kind": kinds.get(t) or ("sub" if t in subs else "orphan")}
        for t in ids]}


def _ledger() -> dict:
    """早期教学版编排器（examples/teaching-orchestrator/）的长任务账本。"""
    return json.loads((docker_cli.REPO_ROOT / "examples/teaching-orchestrator/state.json").read_text(encoding="utf-8"))


SOURCES = {
    "machine": lambda: machine.view(),
    "edge": lambda: _edge("/health"),
    "policy": lambda: _edge("/policy", "policy", main_agent=True),
    "audit": lambda: _edge("/audit", "audit", main_agent=True),
    "inbox": lambda: _edge("/inbox", "inbox", main_agent=True),
    "bob": lambda: _edge("/received-bob", "received", main_agent=True),
    "alice": lambda: _edge("/received-alice", "received", main_agent=True),
    "skills": lambda: _edge("/sandbox/skills", "skills", main_agent=True),
    "journal": lambda: _edge("/sandbox/journal", "entries", main_agent=True),
    "sessions": lambda: _edge("/sandbox/sessions", "sessions", main_agent=True),
    "processes": lambda: _edge("/sandbox/processes", "processes", main_agent=True),
    "loginagent": lambda: _edge("/loginagent-health", main_agent=True),
    "connections": lambda: controlplane_client.request("/connections").get("connections"),
    "containers": lambda: containers.listing(),
    "volumes": lambda: containers.volumes(),
    "checkpoints": lambda: _checkpoints(),
    "threads": lambda: lg_client.post("/threads/search", {"limit": 200}, timeout=8),
    "ledger": lambda: _ledger(),
}


def _read_all_sources() -> dict:
    """并行各取各的，取不到的给 None。"""
    uid = db.current_uid.get()   # 归属隔离靠它，要带进各个工作线程

    def read(source):
        name, fetch = source
        db.current_uid.set(uid)
        try:
            return name, fetch()
        except Exception as exc:
            _log.info("系统状态 %s 读不到：%s: %s", name, type(exc).__name__, exc)
            return name, None

    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(read, SOURCES.items()))


def _threads(checkpoints: dict | None, found: list[dict] | None) -> list[dict] | None:
    """线程以检查点表为准；编排服务的搜索结果只补时间和状态。"""
    if not checkpoints:
        return None
    live = {t["thread_id"]: t for t in found or []}
    return [{**t, "updatedAt": live.get(t["id"], {}).get("updated_at"),
             "status": live.get(t["id"], {}).get("status")} for t in checkpoints["threads"]]


def _mail(inbox: list[dict] | None, bob: list[dict] | None, alice: list[dict] | None) -> dict:
    inbox = inbox or []
    return {"inbox": {"total": len(inbox), "byFrom": dict(Counter(m.get("from") or "bob" for m in inbox)), "latest": inbox[-3:]},
            "received": {"bob": bob or [], "alice": alice or []}}


def outside_mail(compute: str) -> tuple[dict, int]:
    """装在别处那套 HatchOS 里的信箱。主人点进去看才来问，会叫醒那台机器。"""
    try:
        inbox, bob, alice = hatch.look(compute, "/inbox", "/received-bob", "/received-alice")
    except LookupError as exc:
        return {"error": str(exc)}, 404
    except RuntimeError as exc:
        return {"error": str(exc)}, 502
    return _mail(inbox["inbox"], bob["received"], alice["received"]), 200


def snapshot() -> dict:
    s = _read_all_sources()
    checkpoints = s["checkpoints"]
    return {
        "machine": s["machine"],
        "health": {"backend": True, "edge": bool(s["edge"]), "controlPlane": s["connections"] is not None,
                   "sandbox": s["skills"] is not None, "loginagent": bool(s["loginagent"])},
        "sandboxSkills": s["skills"],
        "sandboxDetail": {k: s[k] for k in ("journal", "sessions", "processes")},
        "policy": s["policy"],
        "auditTail": (s["audit"] or [])[-15:][::-1],
        **_mail(s["inbox"], s["bob"], s["alice"]),
        "connections": s["connections"],
        "containers": s["containers"],
        "volumes": s["volumes"],
        "orchestrator": s["ledger"],
        "threads": _threads(checkpoints, s["threads"]),
        "checkpointCount": checkpoints and checkpoints["count"],
    }


def _tail(path: pathlib.Path, lines: int) -> list[str]:
    """文件最后几行，只读末尾一段，按每行最多 600 字节估。"""
    with open(path, "rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - lines * 600))
        return f.read().decode("utf-8", "replace").splitlines()[-lines:]


def merge_logs(parts: list[tuple[str, list[str]]], lines: int = LOG_LINES) -> list[str]:
    """纯函数：几份日志按时间合成一份，每行标明来源。没有时间的行跟着它上面那行走。"""
    rows = []
    for n, (tag, part) in enumerate(parts):
        stamp = ""
        for i, ln in enumerate(part):
            text = _ANSI.sub("", ln)
            m = _STAMP.search(text[:64])
            stamp = m.group(0) if m else stamp
            rows.append((stamp, n, i, f"[{tag}] {text}" if len(parts) > 1 else text))
    return [r[3] for r in sorted(rows, key=lambda r: r[:3])][-lines:]


def logs(source: str) -> dict:
    try:
        if source not in LOG_FILES:
            return {"source": source, "lines": [_ANSI.sub("", x) for x in containers.logs(source, LOG_LINES)]}
        files = [_LOG_DIR / n for n in LOG_FILES[source]]
        parts = [(f"副本 {i + 1}", _tail(p, LOG_LINES)) for i, p in enumerate(files) if p.exists()]
        if not parts:
            return {"source": source, "error": "日志文件还没有生成"}
        return {"source": source, "lines": merge_logs(parts)}
    except LookupError:
        return {"source": source, "error": "unknown log source"}
    except Exception as exc:
        return {"source": source, "error": f"暂时读不到：{exc}"[:300]}


CONNECTION_ACTIONS = ("invite", "confirm", "end", "quarantine", "restore")
# 控制面的拒绝类别 → 给人看的话
CONNECTION_REFUSALS = {
    "stale_generation": "这段连接已经换过了，请看最新状态再操作",
    "stale_version": "这段连接刚刚有变化，请看最新状态再操作",
    "code_mismatch": "核对码对不上，没有确认",
    "code_mismatch_ended": "核对码连续对不上，这次邀请已作废",
    "already_connected": "已经连着了",
    "already_invited": "已经有一个没结束的邀请",
    "already_ended": "这段连接已经结束了",
    "not_pending": "现在不在等待确认的阶段",
    "not_active": "这段连接没有在生效",
    "unknown_connection": "没有这位同伴助手",
}


def change_connection(connection: str, action: str, body: dict) -> tuple[dict, int]:
    """和同伴助手的连接：邀请、确认、断开、恢复、结束，由控制面执行。
    body 里是页面看到的代次、版本和核对码，原样转交，对不对由控制面判定。"""
    if action not in CONNECTION_ACTIONS or not re.fullmatch(r"[a-z0-9-]{1,64}", connection):
        return {"error": "unknown action"}, 400
    sent = {k: body[k] for k in ("generation", "version", "code") if k in body}
    try:
        return controlplane_client.request(f"/connections/{connection}/{action}", sent), 200
    except urllib.error.HTTPError as e:
        try:
            category = str(json.loads(e.read()).get("error", ""))
        except ValueError:
            category = ""
        _log.info("控制面拒绝 %s %s：%s %s", action, connection, e.code, category)
        return ({"error": CONNECTION_REFUSALS.get(category, f"控制面拒绝了（{e.code}）"), "reason": category},
                409 if e.code == 409 else 502)
    except Exception as exc:
        _log.warning("连接管理服务没有响应：%s", exc)
        return {"error": "连接管理服务没有在运行"}, 502
