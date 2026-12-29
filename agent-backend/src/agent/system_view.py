"""设置页要看的整套系统现状（GET /hub/system）、日志（GET /hub/logs）、同伴连接的开关。

每个来源各取各的，取不到就是 None，界面照实显示「暂时读不到」，不连累别的。
只看不动：VM 睡着时这里不会叫醒它。安全盒不在这里：它的管理口令只在前端服务端手里。
"""
import json
import logging
import os
import pathlib
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from agent import containers, db, docker_cli, edge_client, lg_client, lg_store

_log = logging.getLogger(__name__)
LOG_LINES = 150
# 宿主机进程的日志：四个编排副本各写一份，合起来看才是「助手后台」
_LOG_DIR = pathlib.Path(os.environ.get("HATCH_LOG_DIR", "/tmp"))
LOG_FILES = {"backend": [f"langgraph-rep{i}.log" for i in range(4)],
             "frontend": ["chat-ui.log"], "tunnel": ["cloudflared-replica.log"]}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?")


def _edge(path: str, key: str | None = None, main_agent: bool = False):
    r = edge_client.request(path, None, main_agent=main_agent, method="GET", timeout=5)
    if "error" in r:
        return None
    return r.get(key) if key else r


def _control_plane(path: str, body: dict | None = None) -> dict:
    base = os.environ.get("CONTROLPLANE_URL", "http://localhost:19090")
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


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
    """早期教学版编排器（仓库根 agent/）的长任务账本。"""
    return json.loads((docker_cli.REPO_ROOT / "agent" / "state.json").read_text(encoding="utf-8"))


def snapshot() -> dict:
    sources = {
        "edge": lambda: _edge("/health"),
        "policy": lambda: _edge("/policy", "policy", True),
        "audit": lambda: _edge("/audit", "audit", True),
        "inbox": lambda: _edge("/inbox", "inbox", True),
        "bob": lambda: _edge("/received-bob", "received", True),
        "alice": lambda: _edge("/received-alice", "received", True),
        "skills": lambda: _edge("/sandbox/skills", "skills", True),
        "journal": lambda: _edge("/sandbox/journal", "entries", True),
        "sessions": lambda: _edge("/sandbox/sessions", "sessions", True),
        "processes": lambda: _edge("/sandbox/processes", "processes", True),
        "loginagent": lambda: _edge("/loginagent-health", None, True),
        "connections": lambda: _control_plane("/connections").get("connections"),
        "containers": containers.listing,
        "volumes": containers.volumes,
        "checkpoints": _checkpoints,
        "threads": lambda: lg_client.post("/threads/search", {"limit": 200}, timeout=8),
        "ledger": _ledger,
    }

    def one(item):
        name, fn = item
        try:
            return name, fn()
        except Exception as exc:
            _log.info("系统状态 %s 读不到：%s: %s", name, type(exc).__name__, exc)
            return name, None

    uid = db.current_uid.get()   # 归属隔离靠它，要带进各个工作线程

    def scoped(item):
        db.current_uid.set(uid)
        return one(item)

    with ThreadPoolExecutor(max_workers=8) as pool:
        s = dict(pool.map(scoped, sources.items()))
    seen = {t["thread_id"]: t for t in s["threads"] or []}
    by_from: dict[str, int] = {}
    for m in s["inbox"] or []:
        by_from[m.get("from") or "bob"] = by_from.get(m.get("from") or "bob", 0) + 1
    cp = s["checkpoints"]
    return {
        "health": {"backend": True, "edge": bool(s["edge"]), "controlPlane": s["connections"] is not None,
                   "sandbox": s["skills"] is not None, "loginagent": bool(s["loginagent"])},
        "sandboxSkills": s["skills"],
        "sandboxDetail": {k: s[k] for k in ("journal", "sessions", "processes")},
        "policy": s["policy"],
        "auditTail": (s["audit"] or [])[-15:][::-1],
        "inbox": {"total": len(s["inbox"] or []), "byFrom": by_from},
        "received": {"bob": s["bob"] or [], "alice": s["alice"] or []},
        "connections": s["connections"],
        "containers": s["containers"],
        "volumes": s["volumes"],
        "orchestrator": s["ledger"],
        # 线程以检查点表为准；编排服务的搜索结果只补时间和状态
        "threads": [{**t, "updatedAt": seen.get(t["id"], {}).get("updated_at"),
                     "status": seen.get(t["id"], {}).get("status")} for t in cp["threads"]] if cp else None,
        "checkpointCount": cp and cp["count"],
    }


def _tail(path: pathlib.Path, lines: int) -> list[str]:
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


def switch_connection(connection: str, action: str) -> tuple[dict, int]:
    """断开 / 恢复和同伴助手的连接，由控制面执行。"""
    if action not in ("quarantine", "restore") or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", connection):
        return {"error": "unknown action"}, 400
    try:
        return _control_plane(f"/connections/{connection}/{action}", {}), 200
    except urllib.error.HTTPError as e:
        return {"error": f"控制面拒绝了（{e.code}）"}, 502
    except Exception:
        return {"error": "连接管理服务没有在运行"}, 502
