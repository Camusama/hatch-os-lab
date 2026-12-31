#!/usr/bin/env python3
"""架构状态与手动休眠的离线测试（状态判定、文件层探测、休眠的拦截条件）。不连 PG / Docker：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/cells_tests.py
真的睡下与唤醒由 docs/acceptance-battery.md 的 B11、B13–B15 在界面上测。"""
import json
import os
import pathlib
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from agent.api import arch_status
from agent.compute import cells  # noqa: E402

BAD = 0


def check(name, got, want):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name)


V = arch_status.vm_state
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
fs = arch_status._fs()
check("文件层连着", (fs["state"], fs["pending_writes"]), ("connected", 1))
routes["/list"] = (200, {"entries": []})
check("卷没挂上（根是空的）", arch_status._fs()["state"], "disconnected")
routes["/list"] = (403, {"error": "bad token"})
check("口令不对", arch_status._fs()["state"], "disconnected")
srv.shutdown()
srv.server_close()
check("服务不在", arch_status._fs()["state"], "disconnected")

calls = []


class Conn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a):
        return self


cells.db.connect = lambda *a, **k: Conn()
arch_status.arch_status = lambda: {"ok": 1}
cells.sleep_cell = lambda cell, idle: calls.append((cell, idle)) or (True, None)


def hib(state, busy=None):
    calls.clear()
    arch_status._records = dict
    arch_status._vm = lambda _records: {"state": state}
    arch_status._busy = lambda: busy
    return arch_status.hibernate()[1], list(calls)


check("醒着且空闲：走 sleep_cell", hib("running"), (200, [("sandbox", 0)]))
check("有活在跑：拒绝且不停机", hib("running", "忙"), (409, []))
check("已经睡着：幂等", hib("sleeping"), (200, []))
check("唤醒途中：拒绝", hib("waking"), (409, []))
check("状态不明：拒绝", hib("unknown"), (409, []))
cells.sleep_cell = lambda *a: (False, "boom")
check("停机失败如实报错", hib("running")[0], 502)
cells.sleep_cell = lambda *a: (False, None)
check("刚好被用到", hib("running")[0], 409)

# ---- 最近动作：最多 3 条、新的在前；读不到给 None，不冒充「没有」
import datetime as _dt  # noqa: E402


class _Rows:
    def __init__(self, rows): self.rows = rows
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, q, a):
        if "subconversations" in q:
            return type("R", (), {"fetchall": lambda _s: [("kid",)]})()
        if "thread_compute" in q:
            return type("R", (), {"fetchone": lambda _s: ("host",)})()
        if "cut_off" in q:
            return type("R", (), {"fetchone": lambda _s: (_t, {"env": "microvm", "saved": 3, "during": True, "sub_id": "kid"})})()
        targets, tid, subs, most = a
        got = [(t, *r[:4]) for t in targets
               for r in [r for r in reversed(self.rows) if r[4] == t and (t == "fs" or r[5] in (tid, *subs))][:most]]
        return type("R", (), {"fetchall": lambda _s: got})()


_t = _dt.datetime(2026, 12, 28, tzinfo=_dt.timezone.utc)
_real = cells.db.connect
cells.db.connect = lambda *a, **k: _Rows([(i, _t, "exec", f"c{i}", "vm", "kid" if i == 3 else "t") for i in range(5)] + [(6, _t, "exec", "x", "vm", "别的对话"),
    (7, _t, "exec", "y", "host", "别的对话"), (8, _t, "exec", "mac", "host", "t"), (9, _t, "read", "a.md", "fs", "别的对话")])
_a = arch_status._activity("t")
check("VM 只留最近 3 条、新的在前；算上派出去的任务，不算别的对话", [x["detail"] for x in _a["vm"]], ["c4", "c3", "c2"])
check("断过一次的记录带给面板", (_a["cut"]["env"], _a["cut"]["saved"], arch_status._activity("")["cut"]), ("microvm", 3, None))
check("本地电脑的命令单独一份，不混进 VM", ([x["detail"] for x in _a["host"]], _a["cloud"]), (["mac"], []))
check("文件的记录不混进 VM，也不分对话", [x["detail"] for x in _a["fs"]], ["a.md"])
check("没打开对话：不拿别的对话的命令充数", [arch_status._activity("")[k] for k in ("vm", "host", "cloud")], [[], [], []])


def _down(*a, **k):
    raise OSError("down")


cells.db.connect = _down
check("读不到就说读不到", arch_status._activity("t"), dict.fromkeys(("compute", "cut", "vm", "host", "cloud", "microvm", "fs")))
cells.db.connect = _real

# ---- 动手前的唤醒：查不到睡醒登记就不放行，和审批的「查不到就拒绝」同向
from agent.compute import forks  # noqa: E402


class Db:
    """cell_activity 与 forks 两张表的替身，只认 ensure_awake / forks.awake 用到的几条语句。"""

    def __init__(self, cells_=None, forks_=None):
        self.cells, self.forks, self.found = cells_ or {}, forks_ or {}, None

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def fetchone(self): return self.found

    def execute(self, q, args=()):
        key = args[-1] if args else None
        self.found = None
        if q.startswith("update") and "state='running' returning" in q:
            self.found = (1,) if self.cells.get(key) == "running" else None
        elif q.startswith("update") and "set state='running'" in q:
            self.cells[key] = "running"
        elif q.startswith("select state"):
            self.found = (self.cells[key],) if key in self.cells else None
        elif q.startswith("select container"):
            self.found = (self.forks[key],) if key in self.forks else None
        elif q.startswith("select count"):
            self.found = (0,)
        return self


started, up = [], [True]
Provider = type("Provider", (), {"wake_host": lambda _s, c: False, "start": lambda _s, c: started.append(c), "probe": lambda _s, c: {},
                                "read_files": lambda _s, c: None, "is_up": lambda _s, c: up[0]})
timed = []
cells.lifecycle.record = lambda what, scope, seconds: timed.append((what, scope))
_provider_for, cells.vmprovider.provider_for = cells.vmprovider.provider_for, lambda c: Provider()
# 云端 provider 一装配就要找它的命令行工具，CI 上没有；这里只需要知道占不占本机资源
_by_handle = cells.vmprovider.by_handle
cells.vmprovider.by_handle = lambda h: type("P", (), {"local_resources": h.startswith("hatch-")})
cells.pace.wake = lambda why: None


def wake(fn, name, db):
    """(放行了没有, 启动过谁)"""
    started.clear()
    cells.db.connect = (lambda *a, **k: db) if db else _down
    return fn(name) is None, list(started)


check("醒着：放行，不重复启动", wake(cells.ensure_awake, "sandbox", Db({"sandbox": "running"})), (True, []))
check("好好醒着的：没有断过", cells.take_rescued(), False)
up[0] = False
check("登记醒着、其实断了：重新拉起来再放行，并记住断过", (wake(cells.ensure_awake, "sandbox", Db({"sandbox": "running"})), cells.take_rescued(),
      cells.take_rescued()), ((True, ["sandbox"]), True, False))
up[0] = None
check("看不清是不是断了：不乱启动", (wake(cells.ensure_awake, "sandbox", Db({"sandbox": "running"})), cells.take_rescued()), ((True, []), False))
up[0] = True
timed.clear()
_db = Db({"sandbox": "sleeping"})
check("睡着：先叫醒再放行", (wake(cells.ensure_awake, "sandbox", _db), _db.cells["sandbox"]), ((True, ["sandbox"]), "running"))
check("只叫醒沙箱：耗时记在沙箱名下", timed, [("attach", "cell")])
check("库连不上：不放行，也不启动", wake(cells.ensure_awake, "sandbox", None), (False, []))
check("没有登记：不放行", wake(cells.ensure_awake, "peer-bob", Db()), (False, []))
check("副本，库连不上：不放行", wake(forks.awake, "fork-1", None), (False, []))
check("本机副本没有登记：不放行", wake(forks.awake, "fork-1", Db({}, {"fork-1": "hatch-sandbox-fork-1"})), (False, []))
check("本机副本睡着：叫醒", wake(forks.awake, "fork-1", Db({"fork-1": "sleeping"}, {"fork-1": "hatch-sandbox-fork-1"})), (True, ["fork-1"]))
check("副本不挂这份文件，不记耗时", len(timed), 1)
check("云端副本自己管睡醒，本来就没有登记：照常放行", wake(forks.awake, "fork-2", Db({}, {"fork-2": "cloud-machine"})), (True, []))
check("已删除的副本：交给后面说「不存在」", wake(forks.awake, "fork-3", Db()), (True, []))
cells.db.connect, cells.vmprovider.provider_for = _real, _provider_for
cells.vmprovider.by_handle = _by_handle

from agent.threads import task_progress  # noqa: E402
_long = "python3 -c \"print('a', 'b')\"\n" + "x" * 500
check("任务卡拿得到完整命令", task_progress.full_command({"tool": "sandbox_exec", "input": str({"command": _long})}), _long)
check("截断过的旧记录不冒充完整", task_progress.full_command({"tool": "sandbox_exec", "input": "{'command': 'ab…"}), None)

# ---- info 弹窗：从容器里读出的原文 → 端口、挂载、套接字
from agent.api import arch_info  # noqa: E402
_live = arch_info.parse_live(
    "/dev/nbd0 /export/home ext4 rw 0 0\n@@\n  sl local rem st\n"
    "   0: 00000000:2133 00000000:0000 0A 0\n   1: 0B00007F:9F99 00000000:0000 0A 0\n"
    "   2: 00000000:1F49 00000000:0000 01 0\n"
    "   0: 00000000000000000000000000000000:0801 0:0 0A 0\n"
    "   1: 00000000000000000000000001000000:1000 0:0 0A 0\n@@\n/run/livedisk.sock\n")
check("只算对外监听的端口，回环和已建立的连接不算", _live["ports"], [2049, 8499])
check("挂载与套接字", (_live["mounts"], _live["sockets"]),
      ([("/dev/nbd0", "/export/home", "ext4")], ["/run/livedisk.sock"]))

# ---- info 弹窗：按服务、状态、计算分开列，状态照容器实况
def _c(name, up=True, **kw):
    return {"name": f"hatch-{name}", "image": f"i/{name}", "running": up, "ports": [], "mounts": [], "env": {}, **kw}


_store = {"fileserver": _c("fileserver", env={"DEV": "/dev/nbd0", "VOL": "v", "HOME_API_LISTEN": "127.0.0.1:18083"})}
_cs = {"peer-bob": _c("peer-bob"), "new-thing": _c("new-thing"), "sentinel": _c("sentinel"),
       "sandbox": _c("sandbox", up=False, env={"HTTP_PROXY": "http://egress-gate:3128"}),
       "egress-gate": _c("egress"), "runtime-cell": _c("runtime", up=False),
       "edge": _c("edge", ports=[{"host_ip": "127.0.0.1", "host_port": 17088, "container_port": 8006}])}
_saved = (arch_info.containers, arch_info.edge_client, arch_info._ends, arch_info._port_of)
arch_info.containers = types.SimpleNamespace(
    inspect_all=lambda: _cs, storage=lambda: _store, storage_host=lambda: "unix:///x/.colima-hatch/fs/docker.sock", host=lambda: "unix:///x/.colima-hatch/default/docker.sock",
    read_live=lambda *_: "/dev/nbd0 /export/home ext4 rw 0 0\n@@\n@@\n")
arch_info.edge_client = types.SimpleNamespace(DEFAULT_URL="", request=lambda *a, **k: {"sandbox": {"port": 8009}})
arch_info._ends = lambda: []
arch_info._port_of = lambda env, _d: {"EDGE_URL": 18088, "HOME_API_URL": 18083}[env]
_vm, _fs = arch_info.vm_info(), arch_info.fs_info()
_names = lambda g: [(c["name"], c["running"]) for c in g["containers"]]  # noqa: E731
check("VM 弹窗：服务、状态、计算、同伴，依次四组", [g["title"].split("：")[0] for g in _vm["groups"]],
      ["服务", "状态", "计算", "同伴的隔离环境"])
check("VM 弹窗：计算只有主沙箱，状态照实况", _names(_vm["groups"][2]), [("hatch-sandbox", False)])
check("VM 弹窗：没写说明的新服务也列进服务", _names(_vm["groups"][0]),
      [("hatch-edge", True), ("hatch-sentinel", True), ("hatch-egress", True),
       ("hatch-runtime", False), ("hatch-new-thing", True)])
check("VM 弹窗：每个容器恰好出现一次", sorted(n for g in _vm["groups"] for n, _ in _names(g)),
      sorted(c["name"] for c in _cs.values()))
check("FS 弹窗：看的是存储那台 VM 里的文件服务", (_names(_fs["groups"][0]), _fs["ports"][0]["value"]),
      ([("hatch-fileserver", True)], "宿主机 127.0.0.1:18083 → 存储 VM 同一个口"))
arch_info.containers, arch_info.edge_client, arch_info._ends, arch_info._port_of = _saved

check("VM 弹窗：入口写明平台层守着的口和容器真正映射的口", _vm["ports"][0]["value"], "宿主机 127.0.0.1:18088（平台层守着）→ 127.0.0.1:17088 → 容器 8006")

arch_info.vm_info = lambda: 1 / 0
arch_info.fs_info = lambda _awake: {"containers": []}
check("一边查不到不连累另一边，也不给写死的值", arch_info.info(),
      {"vm": {"error": "暂时查不到容器信息"}, "fs": {"containers": []}})

print("\n失败", BAD)
sys.exit(bool(BAD))
