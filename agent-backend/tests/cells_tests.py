#!/usr/bin/env python3
"""架构状态与手动休眠的离线测试（状态判定、文件层探测、休眠的拦截条件）。不连 PG / Docker：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/cells_tests.py
真的睡下与唤醒由 docs/acceptance-battery.md 的 B11、B13–B15 在界面上测。"""
import json
import os
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from agent import cells  # noqa: E402

BAD = 0


def check(name, got, want):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name)


V = cells.vm_state
check("登记醒、容器开着", V("running", None, None, True), "running")
check("登记睡、容器停了", V("sleeping", None, None, False), "sleeping")
check("登记醒、容器却停了：不冒充运行", V("running", None, None, False), "stopped")
check("登记睡、容器却开着：以容器为准", V("sleeping", None, None, True), "running")
check("查不到容器：不猜", V("running", None, None, None), "unknown")
check("唤醒中", V("sleeping", "waking", 1.0, True), "waking")
check("正在休眠", V("running", "sleeping", 1.0, True), "going_to_sleep")
check("过期的切换标记不算数", V("sleeping", "waking", 999.0, False), "sleeping")

routes = {}


class Home(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        code, obj = routes[self.path.split("?")[0]]
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = HTTPServer(("127.0.0.1", 0), Home)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["HOME_API_URL"] = f"http://127.0.0.1:{srv.server_port}"
routes.update({"/list": (200, {"entries": ["memory/"]}),
               "/staged": (200, {"staged": [{"status": "applied"}, {"status": "pending"}]})})
fs = cells._fs()
check("文件层连着", (fs["state"], fs["pending_writes"]), ("connected", 1))
routes["/list"] = (200, {"entries": []})
check("卷没挂上（根是空的）", cells._fs()["state"], "disconnected")
routes["/list"] = (403, {"error": "bad token"})
check("口令不对", cells._fs()["state"], "disconnected")
srv.shutdown()
srv.server_close()
check("服务不在", cells._fs()["state"], "disconnected")

calls = []


class Conn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a):
        return self


cells.db.connect = lambda *a, **k: Conn()
cells.arch_status = lambda: {"ok": 1}
cells.sleep_cell = lambda cell, idle: calls.append((cell, idle)) or (True, None)


def hib(state, busy=None):
    calls.clear()
    cells._vm = lambda: {"state": state}
    cells._busy = lambda: busy
    return cells.hibernate()[1], list(calls)


check("醒着且空闲：走 sleep_cell", hib("running"), (200, [("sandbox", 0)]))
check("有活在跑：拒绝且不停机", hib("running", "忙"), (409, []))
check("已经睡着：幂等", hib("sleeping"), (200, []))
check("唤醒途中：拒绝", hib("waking"), (409, []))
check("状态不明：拒绝", hib("unknown"), (409, []))
cells.sleep_cell = lambda *a: (False, "boom")
check("停机失败如实报错", hib("running")[0], 502)
cells.sleep_cell = lambda *a: (False, None)
check("刚好被用到", hib("running")[0], 409)
print("\n失败", BAD)
sys.exit(bool(BAD))
