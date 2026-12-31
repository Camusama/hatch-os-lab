#!/usr/bin/env python3
"""整台 VM 的睡与醒，编排层这一半：谁会叫醒它、谁只看不叫、什么时候许它睡。假的平台层（真 unix 套接字），不碰真 VM。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/machine_tests.py
"""
import json
import os
import pathlib
import socketserver
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
_dir = tempfile.mkdtemp(prefix="pl", dir="/tmp")   # unix 套接字的路径不能太长
os.environ["PLATFORM_SOCK"] = f"{_dir}/s"
from agent.api import arch_info, arch_status
from agent.background import warden
from agent.clients import docker_cli, edge_client, platform_client
from agent.compute import cells, machine
from agent.storage import home_client  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


vm = {"state": "asleep", "idle_s": 0, "active_connections": 0, "wake_fails": False, "asked": []}


class Platform(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def address_string(self):
        return "unix"

    def _send(self, code, **extra):
        body = json.dumps({**{k: vm[k] for k in ("state", "idle_s", "active_connections")}, "last_wake": None, "error": None, **extra}).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(200)

    def do_POST(self):
        vm["asked"].append(self.path)
        if self.path.startswith("/wake"):
            if vm["wake_fails"]:
                return self._send(503, error="boom")
            vm["state"] = "awake"
        else:
            vm["state"] = "asleep"
        self._send(200)


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


threading.Thread(target=Server(os.environ["PLATFORM_SOCK"], Platform).serve_forever, daemon=True).start()


def given(state, **kw):
    vm.update({"state": state, "idle_s": 0, "active_connections": 0, "wake_fails": False, **kw})
    vm["asked"].clear()


# ---- 口对得上：客户端里那张表和平台层自己的配置是同一份
cfg = json.loads((pathlib.Path(__file__).resolve().parents[2] / "platform-layer/hatch.json").read_text())["services"].values()
check("守着的口与平台层配置一致", platform_client.PORTS, {s["listen"]: (s.get("observe"), s["upstream"]) for s in cfg})
check("只看的走观察口", platform_client.look("http://localhost:18088"), "http://localhost:19188")
check("文件服务不归平台层守：直接连", platform_client.look("http://localhost:18083"), "http://localhost:18083")
check("别的地址原样", platform_client.look("http://127.0.0.1:28083"), "http://127.0.0.1:28083")
check("别的主机上的同号端口也不归它管", platform_client.guards("http://10.0.0.2:18088"), False)

# ---- 谁会叫醒整台
sent = []


class Reply:
    def __init__(self, req): sent.append((req.full_url, vm["state"]))
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return b'{"entries": []}'


edge_client.urllib.request.urlopen = lambda req, timeout=0: Reply(req)
given("asleep")
home_client.request("/read?path=a")
check("读备忘：整台睡着也直接读，不叫醒它", (sent, vm["asked"]), ([("http://localhost:18083/read?path=a", "asleep")], []))
sent.clear()
home_client.request("/write", {"path": "a", "content": "x"})
check("写文件：同样不叫醒", (sent, vm["asked"]), ([("http://localhost:18083/write", "asleep")], []))
sent.clear()
given("asleep")
edge_client.request("/sandbox/exec", {"cmd": "x"})
check("跑命令：同样先醒再发", (sent[0][1], vm["asked"]), ("awake", ["/wake?auto=1"]))
given("awake")
edge_client.request("/sandbox/exec", {"cmd": "x"})
check("本来就醒着：不多此一举", vm["asked"], [])
sent.clear()
given("asleep")
edge_client.request("/inbox", None, method="GET", look=True)
arch_status._fs()
check("只看的：不叫醒；整台睡着时文件那行照样去问文件服务", (vm["asked"], [u for u, _ in sent][:2]), ([], ["http://localhost:19188/inbox", "http://localhost:18083/list?path=."]))
sent.clear()
given("asleep", wake_fails=True)
r = edge_client.request("/send-bob", {"payload": "x"})
check("叫不醒：说明原因，一个字节都没发", ("boom" in r["error"], sent), (True, []))

ran = []
docker_cli.subprocess.run = lambda argv, **k: ran.append((argv[1], vm["state"])) or type("P", (), {"returncode": 0, "stdout": b"true", "stderr": b""})()
os.environ.pop("DOCKER_HOST", None)
given("asleep")
docker_cli.run("inspect", "x", look=True)
check("只看容器：不叫醒", (ran, vm["asked"]), ([("inspect", "asleep")], []))
docker_cli.run("compose", "start", "sandbox")
check("启停容器：先醒", ran[-1], ("compose", "awake"))
given("asleep")
os.environ["DOCKER_HOST"] = "unix:///elsewhere.sock"
docker_cli.run("compose", "start", "sandbox")
check("docker 指向别处时与平台层无关", vm["asked"], [])
os.environ.pop("DOCKER_HOST")


# ---- 面板：整台没醒着时，沙箱和文件怎么显示
class Db:
    """只回答这里会问到的几条：(在跑的任务, 没送到的消息, 醒着的 cell)。"""
    def __init__(self, task=False, mail=False, cell=False): self.a, self.q = {"subconversations": task, "outbox": mail, "cell_activity": cell}, ""
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, q, *_a): self.q = q; return self
    def fetchone(self): return (1,) if next(v for k, v in self.a.items() if k in self.q) else None


def with_db(**kw):
    machine.db.connect = lambda *a, **k: Db(**kw)


def shut_midway(*_a, **_k):
    vm["state"] = "going_to_sleep"   # 问状态时还醒着，真去连时刚好开始停
    raise ConnectionResetError


real_request, home_client.request = home_client.request, shut_midway
given("awake")
check("整台开始停：和文件无关，连不上就照实说", arch_status._fs()["state"], "disconnected")
home_client.request = lambda *a, **k: (_ for _ in ()).throw(ConnectionRefusedError())
given("awake")
check("整台醒着、文件服务真坏了：照实说未连接", arch_status._fs()["state"], "disconnected")
home_client.request = real_request

looked = []
cells.vmprovider.provider_for = lambda c: type("P", (), {"is_up": lambda _s, _c: looked.append(c) or True})()
for state, want in (("asleep", "sleeping"), ("waking", "waking"), ("going_to_sleep", "going_to_sleep")):
    given(state)
    rec = {cells.VM: ("running", None, None, None, None, None)}
    check(f"整台 {state}：沙箱跟着变", arch_status._vm(rec)["state"], want)
check("整台没醒着时不去问容器", looked, [])
given("waking")
check("里层本来就睡着的，不跟着显示唤醒中", arch_status._vm({cells.VM: ("sleeping",) + (None,) * 5})["state"], "sleeping")
check("弹窗也不为看说明叫醒它", ("没醒着" in arch_info.info()["vm"]["error"], vm["asked"]), (True, []))

# ---- 什么时候许整台睡
machine.lg_client.post = lambda *a, **k: []
full = 15 * 60


def idle_round(idle=full + 1, conns=0, **db):
    given("awake", idle_s=idle, active_connections=conns)
    with_db(**db)
    machine.sleep_if_idle()
    return vm["asked"][:]


check("里层都睡了、也闲够了：停", idle_round(), ["/sleep?idle_s=900"])
check("还没闲够：不停", idle_round(idle=100), [])
check("还有连接：不停", idle_round(conns=1), [])
check("沙箱或同伴还醒着：不停", idle_round(cell=True), [])
check("有任务在跑：不停", idle_round(task=True), [])
check("有没送到的消息：不停", idle_round(mail=True), [])
given("asleep")
with_db()
machine.sleep_if_idle()
check("已经睡着：什么都不做", vm["asked"], [])

arch_status.arch_status = lambda: {"ok": 1}


def button(up, state, **db):
    given(state)
    with_db(**db)
    out, code = arch_status.switch_machine(up)
    return code, vm["asked"][:], out.get("error", "")


check("手动休眠：不看闲置", button(False, "awake")[:2], (200, ["/sleep?idle_s=0"]))
check("手动休眠，有任务：拦下并说明", button(False, "awake", task=True), (409, [], "有任务正在进行，等它结束再休眠。"))
check("手动唤醒：刚失败过也再试", button(True, "asleep")[:2], (200, ["/wake"]))
check("正在切换时再点：不重复发", button(True, "waking")[:2], (409, []))
check("已经是那个状态：幂等", button(False, "asleep")[:2], (200, []))

given("awake")
with_db()
check("换一台：请平台层换", (arch_status.renew_machine()[1], vm["asked"]), (200, ["/renew"]))
given("awake")
with_db(task=True)
check("换一台，有任务在跑：拦下并说明", (arch_status.renew_machine(), vm["asked"]), (({"error": "有任务正在进行，等它结束再换。"}, 409), []))

# ---- 协调器：睡着时不碰它；有没送到的才叫醒
given("asleep")
with_db()
machine.wake_for_outbox()
check("睡着、没有待送的：不叫醒", vm["asked"], [])
with_db(mail=True)
machine.wake_for_outbox()
check("睡着、有待送的：叫醒", vm["asked"], ["/wake?auto=1"])
given("awake", idle_s=full - 100)
check("快闲够了：到点再看", round(machine.seconds_to_check()), 101)
given("awake", idle_s=full * 3)
check("闲够了却没睡成：隔一阵再看，不空转", machine.seconds_to_check(), 60)


class Routines(Db):
    def fetchone(self): return (None,) if "routines" in self.q else (-5000.0,)


given("asleep")
check("整台睡着：登记里写着醒着的 cell 不催协调器空转", warden._seconds_to_next_event(Routines()), 900)

# ---- 动手前：登记醒着但整台刚醒，要等里面能接话
started = []
P = type("P", (), {"start": lambda _s, c: started.append(c), "probe": lambda _s, c: {}, "wake_host": lambda _s, c: host.pop(), "is_up": lambda _s, c: True, "read_files": lambda _s, c: unread[0]})
cells.vmprovider.provider_for = lambda c: P()
cells.db.connect = lambda *a, **k: type("R", (Db,), {"fetchone": lambda _s: (1,)})()
host, unread, timed = [True], [None], []
cells.lifecycle.record = lambda what, scope, seconds: timed.append((what, scope, seconds >= 0))
check("整台刚醒：再确认沙箱能接话才放行", (cells.ensure_awake("sandbox"), started), (None, ["sandbox"]))
check("记下从要用到读到文件花了多久", timed, [("attach", "vm", True)])
host, unread = [True], ["没挂上"]
check("醒了但文件没挂好：不放行，也不记成功的耗时", ("文件没有挂好" in cells.ensure_awake("sandbox"), len(timed)), (True, 1))
started.clear()
host = [False]
check("整台本来就醒着：直接放行", (cells.ensure_awake("sandbox"), started), (None, []))

platform_client.SOCK = f"{_dir}/gone"
t0 = time.monotonic()
check("平台层没在跑：状态不明，不冒充睡着", (machine.state(), arch_status._vm({})["state"]), ("unknown", "unknown"))
r = edge_client.request("/send-bob", {"payload": "x"})
check("平台层没在跑：马上说清楚，不干等", ("平台层没有应答" in r["error"], time.monotonic() - t0 < 1), (True, True))

print("\n失败", BAD)
os._exit(bool(BAD))
