#!/usr/bin/env python3
"""「说的、显示的要和事实一致」的离线测试：写备忘的回执、被拒任务的状态、子任务没办成。
不连 PG / 模型 / 真实文件服务：
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/honest_status_tests.py
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FS = {"mode": "applied"}


class FakeFS(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if FS["mode"] == "400":
            return self._send(400, {"error": "path not allowed"})
        if FS["mode"] == "conflict":
            return self._send(409, {"error": "already exists"})
        self._send(200, {"path": "memory/notes.md", "sha256": "c" * 64})

    def do_GET(self):
        self._send(200, {"path": "memory/notes.md", "content": "旧", "size": 3, "sha256": "a" * 64, "truncated": False, "binary": False})


srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeFS)
threading.Thread(target=srv.serve_forever, daemon=True).start()
for k in ("DATABASE_URL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
    os.environ.pop(k, None)
os.environ["HOME_API_URL"] = f"http://127.0.0.1:{srv.server_port}"
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull   # 别把模拟动作写进真的事件日志
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from integrations.hatchos import edge_client
from agent.common import db, runctx
from agent.compute import cells, computes, forks
from agent.policy import deny_ledger as L
from agent.policy import decisions as D  # noqa: E402
from agent.policy import gate  # noqa: E402
from agent.threads import tasks as H  # noqa: E402
from agent.tools import files as G, forks as TF, peers as P, registry  # noqa: E402,F401

BAD = 0


def check(name, ok, detail=""):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name + (f"  —— {detail}" if detail and not ok else ""))


gate.exec_gate = lambda a, c, e: None


# ---- 1 写备忘的回执
def write(mode, **kw):
    FS["mode"] = mode
    return G.write_file.invoke({"path": "memory/notes.md", "content": "x", **kw})


out = write("applied")
check("真写进去才返回「已写好」", out.startswith("已写好"), out)
out = write("conflict")
check("已经有这个文件、没说看到哪一版 → 没有写成", out.startswith("没有写成") and "已经有这个文件" in out, out)
out = write("applied", seen="b" * 12)
check("读过之后被改过 → 没有写成", out.startswith("没有写成") and "又被改过" in out, out)
check("带着读到的那一版 → 写好", write("applied", seen="a" * 12).startswith("已写好"), True)
check("读的时候给出版本", G.read_file.invoke({"path": "memory/notes.md"}) == "[版本 aaaaaaaaaaaa]\n旧", G.read_file.invoke({"path": "memory/notes.md"}))
out = write("400")
check("文件服务拒收 → 没有写成", out.startswith("没有写成"), out)
out = G.edit_file.invoke({"path": "memory/notes.md", "old": "没有的", "new": "x"})
check("要换的原文找不到 → 没有改", out.startswith("没有改") and "找不到" in out, out)

# ---- 2 同步任务的状态：真的走一遍 tracked
rows = {}
H.task_start = lambda kind, title, conv="", **kw: "t"
H.task_update = lambda tid, status, note=None, result=None, progress=None: rows.update(
    status=status, note=note, result=result)


class _Row:
    def __init__(self, r): self.r = r
    def fetchone(self): return self.r


class _PG:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, *a): return _Row((0,))


db.connect = lambda *a, **k: _PG()
runctx.thread_id = lambda: "th"
computes.current = lambda: computes.HATCHOS
forks.counts = lambda c: (1, 1)
out = TF.fork_sandbox.invoke({"name": "第二台"})
check("复制到上限 → 工具仍返回结构化拒绝", L.parse_denied(out) and "fork_cap_reached" in out, out)
check("复制到上限 → 面板是失败，不是已完成", rows["status"] == "failed", rows)
check("面板上是大白话，不是内部 JSON", rows["result"].startswith("没有新建") and "{" not in rows["result"]
      and "fork" not in rows["result"], rows)
seen = iter([(0, 0), (1, 1)])   # 预查时还有空位，登记时已被别人占掉
L.fork_latch_reset("th")
forks.counts = lambda c: next(seen)
gate.exec_gate = lambda a, c, e: None
TF.fork_sandbox.invoke({"name": "并发"})
check("并发抢占时被拒 → 同样是失败", rows["status"] == "failed" and rows["result"].startswith("没有新建"), rows)
L.fork_latch_reset("th")
forks.counts = lambda c: (0, 0)
for reason in ("sealed", "owner_denied"):
    gate.exec_gate = lambda a, c, e, r=reason: L.record_denial("x" + r, a, c, r, r)
    TF.fork_sandbox.invoke({"name": "n"})
    check(f"{reason} 拒绝 → 失败", rows["status"] == "failed" and rows["result"].startswith("没有执行"), rows)
gate.exec_gate = lambda a, c, e: None
TF.fork_sandbox.invoke({"name": "n", "from_checkpoint": "乱写"})
check("参数不对、没建成 → 失败", rows["status"] == "failed", rows)

cells.ensure_awake = lambda cell: None
cells.touch = lambda cell: None
edge_client.request = lambda path, *a, **k: {"bob_reply": "错误处理要写在最外层。"}
P.ask_peer.invoke({"question": "q"})
check("回答里碰巧有「错误」二字，仍是完成", rows["status"] == "done", rows)
edge_client.request = lambda path, *a, **k: {"error": "down"}
P.ask_peer.invoke({"question": "q"})
check("问不通 → 失败", rows["status"] == "failed", rows)
send = {"error": "down"}
edge_client.request = lambda path, *a, **k: ({"decision": "approved", "hash": "h" * 64} if "propose" in path else send)
P.message_peer.invoke({"content": "hi"})
check("审查过了但没送达 → 失败", rows["status"] == "failed" and "没有送达" in rows["result"], rows)
send = {"delivered": False, "queued": True, "message_id": "m1"}
P.message_peer.invoke({"content": "hi"})
check("还在发件箱里 → 不显示完成，写明会自动重试", rows["status"] == "failed" and "还没有送达" in rows["result"] and "自动重试" in rows["result"], rows)
send = {"delivered": True}
P.message_peer.invoke({"content": "hi"})
check("真送达 → 完成", rows["status"] == "done", rows)

# ---- 3 子任务：run 正常收尾不等于办成
deny = {"type": "tool", "content": L.record_denial("c", "sandbox_exec", "x", "sealed", "sealed")}
good = {"type": "tool", "content": "$ echo 42\n42"}
check("自己汇报没办成 → 失败", D.not_done([good], "**没办成：** 网络不通"))
check("最后一次动手被拒 → 失败", D.not_done([deny], "大概是 42"))
check("被拒后换办法办成 → 完成", not D.not_done([deny, good], "是 42"))
check("正常办成 → 完成", not D.not_done([good], "是 42"))
check("没用工具的回答 → 完成", not D.not_done([], "巴黎"))
check("普通 JSON 结果不当成拒绝", L.parse_denied('{"denied": false}') is None and L.parse_denied("{坏的") is None)
sys.exit(1 if BAD else 0)
