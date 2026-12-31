#!/usr/bin/env python3
"""平台层的离线测试：假 VM、真套接字。跑法：/usr/bin/python3 platform-layer/tests.py"""
import ast
import asyncio
import json
import pathlib
import socket
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import server  # noqa: E402
from door import PageDoor  # noqa: E402
from relay import Service  # noqa: E402
from vm import VM, FileService, VMError, answers  # noqa: E402

SECRET = b"CANARY-9f3a-do-not-look"
bad = 0


def check(name, ok, detail=""):
    global bad
    bad += not ok
    print(("PASS  " if ok else "FAIL  ") + name + (f"  {detail}" if detail and not ok else ""), flush=True)


class FakeVM:
    def __init__(self, wake_s=0.3, fail=False):
        self.up, self.starts, self.stops, self.wake_s, self.fail, self.stop_fail = False, 0, 0, wake_s, fail, False

    async def running(self):
        return self.up

    async def wake(self):
        self.starts += 1
        await asyncio.sleep(self.wake_s)
        if self.fail:
            raise VMError("boom")
        self.up = True
        return {"vm_s": self.wake_s, "ready_s": self.wake_s}

    async def stop(self):
        self.stops += 1
        await asyncio.sleep(0.2)
        if self.stop_fail:
            raise VMError("busy")
        self.up = False

    async def undo_stop(self):
        pass

    def machine(self):
        return None

    async def replace(self):
        self.replaced = not self.up


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def rig(**kw):
    """一个假 VM + 一个记下收到什么的上游 + 主口和观察口。"""
    vm, lines, received = FakeVM(**kw), [], []
    gate = server.Gate(vm, lambda event, **f: lines.append({"event": event, **f}))

    async def upstream(reader, writer):
        data = await reader.read(1 << 20)
        received.append(data)
        writer.write(b"ok:" + data)
        await writer.drain()
        writer.close()
    up, a, b = free_port(), free_port(), free_port()
    await asyncio.start_server(upstream, "127.0.0.1", up)
    await Service("edge", a, up, True, gate, gate.log).start()
    await Service("edge:observe", b, up, False, gate, gate.log).start()
    return vm, gate, lines, received, a, b


async def talk(port, data, give_up=None):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(data)
    try:
        return await asyncio.wait_for(reader.read(1 << 20), give_up)
    except asyncio.TimeoutError:
        return None
    except ConnectionError:
        return b""
    finally:
        writer.close()


async def settled(gate):
    """客户端读完就返回了，平台层那头还差一步收尾；等它收完再看状态。"""
    while gate.active:
        await asyncio.sleep(0.01)


async def relay_tests():
    vm, gate, lines, received, port, observe = await rig()
    answers = await asyncio.gather(*(talk(port, SECRET + str(i).encode()) for i in range(5)))
    await settled(gate)
    check("睡着时同时来五个连接：只启动一次，五个都送到", vm.starts == 1 and all(answers) and len(received) == 5)
    check("内容原样送达，每份一次", sorted(received) == [SECRET + str(i).encode() for i in range(5)])
    check("日志里没有任何内容", SECRET.decode() not in json.dumps(lines) and any(x["event"] == "conn" for x in lines))

    check("刚用过：自动休眠被拒", await gate.sleep(900) == "刚刚还有人用过 VM" and vm.up)
    before = gate.last_traffic
    check("醒着时观察口能用，也不刷新活动时间", await talk(observe, b"x") == b"ok:x" and gate.last_traffic == before)
    check("手动休眠：不看闲置，立刻停", await gate.sleep(0) is None and not vm.up and gate.state == "asleep")
    received.clear()
    check("睡着时观察口直接断开，不叫醒", await talk(observe, b"x") == b"" and vm.starts == 1 and not received)

    vm.wake_s = 0.6
    gone = await talk(port, b"impatient", give_up=0.15)
    await asyncio.sleep(0.8)
    check("发送方没等到就走了：VM 照样醒，但它的字节一个都没送", gone is None and vm.up and received == [])
    check("它重试时正好送达一次", await talk(port, b"impatient") == b"ok:impatient" and received == [b"impatient"])
    await settled(gate)

    hold = asyncio.ensure_future(gate.sleep(0))
    await asyncio.sleep(0.05)
    check("正在往下停时来的连接：等停完再叫醒，照样送达",
          gate.state == "going_to_sleep" and await talk(port, b"mid") == b"ok:mid" and await hold is None and vm.starts == 3)
    await settled(gate)

    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    await asyncio.sleep(0.05)
    check("还有连接开着：手动也不停", await gate.sleep(0) == "还有连接在用 VM" and vm.up)
    writer.close()
    await asyncio.sleep(0.05)

    vm.stop_fail = True
    refused = await gate.sleep(0)
    check("停到一半失败：说明原因，并恢复到醒着", "busy" in (refused or "") and gate.is_awake())

    vm, gate, lines, received, port, _ = await rig(fail=True)
    check("叫不醒：连接被断开，没有送出任何字节", await talk(port, b"x") == b"" and received == [])
    await talk(port, b"x")
    check("刚失败过：不反复冷启动", vm.starts == 1)
    vm.fail = False
    await gate.ensure_awake("asked", retry=True)
    check("主人手动点唤醒：马上再试", gate.is_awake() and vm.starts == 2)


def blind_test():
    """relay.py 里收到的字节只能：判空、数长度、存进列表、原样写出。别的用法一律算看了内容。"""
    tree = ast.parse((HERE / "relay.py").read_text(encoding="utf-8"))
    parents = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    odd, seen = [], 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "chunk" and isinstance(node.ctx, ast.Load):
            seen += 1
            p = parents[node]
            call = (p.func.attr if isinstance(p.func, ast.Attribute) else getattr(p.func, "id", "")) \
                if isinstance(p, ast.Call) else ""
            if not (call in ("len", "write", "append") or (isinstance(p, ast.UnaryOp) and isinstance(p.op, ast.Not))):
                odd.append(node.lineno)
    check("守门代码只搬字节、数字节（语法树）", seen >= 6 and not odd, f"行 {odd}")
    used = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    check("守门代码没有引入解析或解密的库", used == {"asyncio", "itertools", "time"}, str(used))


def guard_tests():
    with tempfile.TemporaryDirectory() as d:
        for home in ("/Volumes/Homelab/colima", "~/.colima", "~", "~/.colima-not-there"):
            try:
                VM({"colima_home": home}, d)
                check(f"拒绝管 {home}", False)
            except VMError:
                check(f"拒绝管 {home}", True)
        cfg = json.loads((HERE / "hatch.json").read_text(encoding="utf-8"))
        home = pathlib.Path(d) / ".colima-hatch"   # 不依赖本机真有那台 VM
        (home / "default").mkdir(parents=True)
        (home / "default" / "colima.yaml").touch()
        env = VM({**cfg, "colima_home": str(home)}, d).env
        check("落点写死在 hatch 那台", env["COLIMA_HOME"].endswith("/.colima-hatch")
              and env["DOCKER_HOST"] == f"unix://{env['COLIMA_HOME']}/default/docker.sock")


async def record_tests():
    """该等哪些容器：睡前名单只用一次；没有名单只等常驻服务，不去等各自睡下的沙箱。"""
    with tempfile.TemporaryDirectory() as d:
        home = pathlib.Path(d) / ".colima-hatch"
        (home / "default").mkdir(parents=True)
        (home / "default" / "colima.yaml").touch()
        vm = VM({"colima_home": str(home), "identity": "edge", "required": ["edge", "runtime"], "start_last": ["runtime"],
                 "probes": [], "before_stop": [["stop", "runtime"]], "ready_timeout_s": 1.5}, d)
        box, hiccups = {"edge": True, "runtime": True, "sandbox": True}, [0]
        up = [True]

        async def running():
            return up[0]

        async def containers():
            if hiccups[0]:
                hiccups[0] -= 1
                raise VMError("docker 还没答话")
            return {n: (on, "-") for n, on in box.items()}

        async def must(*argv, timeout=60):
            if argv[:2] == ("colima", "stop"):
                up[0] = False
            elif argv[:2] == ("colima", "start"):
                up[0] = True
                hiccups[0] = 1
            elif argv[1] in ("stop", "start"):
                box.update({n: argv[1] == "start" for n in argv[2:]})
            return ""
        vm.running, vm._containers, vm._must = running, containers, must
        await vm.stop()
        check("停之前记下谁在跑", json.loads(vm.record.read_text()) == ["edge", "runtime", "sandbox"])
        await vm.wake()
        check("醒来把收掉的开回来，名单用完就删", box["runtime"] and not vm.record.exists())
        box["sandbox"] = False   # 沙箱后来自己睡了，平台层又重启一次
        t0 = time.monotonic()
        await vm.wake()
        check("平台层重启：不等也不叫醒各自睡下的沙箱", time.monotonic() - t0 < 1 and not box["sandbox"])


async def renew_tests():
    """换机器：只删系统盘，数据盘和配置都在；认不出数据盘就不动手；换到一半断了，下次能接上。"""
    with tempfile.TemporaryDirectory() as d:
        home, state = pathlib.Path(d) / ".colima-hatch", pathlib.Path(d) / "state"
        state.mkdir()
        config, disk, noted = home / "default/colima.yaml", home / "_lima/_disks/colima/datadisk", home / "_store/colima.json"
        for f, text in ((config, "cpu: 2"), (disk, "DATA"), (noted, '{"disk_formatted": true}')):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        vm, ran = VM({"colima_home": str(home)}, state), []

        async def down():
            return False

        async def must(*argv, timeout=60):
            ran.append(argv)
            config.unlink()
        vm.running, vm._must = down, must
        await vm.replace()
        check("换机器：删的时候不碰数据盘，配置放回原处", len(ran) == 1 and "--data" not in ran[0] and "-d" not in ran[0]
              and disk.read_text() == "DATA" and config.read_text() == "cpu: 2" and vm.machine()["number"] == 2)
        vm.kept_config.write_text("cpu: 2")
        config.unlink()
        check("换到一半被打断：下次先把配置放回去", VM({"colima_home": str(home)}, state).home == home.resolve() and config.read_text() == "cpu: 2")
        noted.write_text('{"disk_formatted": false}')
        try:
            await vm.replace()
            check("认不出数据盘：不动手", False)
        except VMError:
            check("认不出数据盘：不动手", len(ran) == 1)
    fake = FakeVM()
    gate = server.Gate(fake, lambda *_a, **_k: None)
    await gate.ensure_awake("t")
    gate.enter()
    check("还有人在用：不换", await gate.renew() == "还有连接在用 VM" and fake.stops == 0)
    gate.leave()
    check("换好了就是醒着的，而且是停好之后才换", await gate.renew() is None and gate.is_awake() and fake.replaced and fake.starts == 2)


FILES = """import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(403); self.end_headers()
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


async def files_tests():
    """文件服务看住：没应答就起，开着什么都不做，死了再拉；计算那台醒来前它得先在。"""
    port, said, home = free_port(), [], pathlib.Path(tempfile.mkdtemp())
    (home / "serve.py").write_text(FILES)
    files = FileService({"command": [sys.executable, home / "serve.py"], "probe": [port, "/"], "ready_timeout_s": 5},
                        lambda e, **_: said.append(e), home)
    files.command.append(str(port))
    vm = FakeVM(wake_s=0)
    up_first = []
    gate = server.Gate(vm, lambda e, **f: None, files)
    real_wake = vm.wake

    async def wake():
        up_first.append(await answers(port, "/"))
        return await real_wake()
    vm.wake = wake
    await gate.ensure_awake("test")
    check("叫醒计算那台之前，先把文件服务起好", up_first == [True] and vm.up)
    child = files._child
    await gate.sleep(0)
    await files.ensure()
    check("计算那台睡下，文件服务不动", files._child is child and child.returncode is None and not vm.up)
    child.kill()
    await child.wait()
    await asyncio.gather(files.ensure(), files.ensure())
    check("死了就再拉起来，同时来两次也只起一个", await answers(port, "/") and said == ["files_starting", "files_ready"] * 2)
    await files._stop()
    files.command = [sys.executable, "-c", "raise SystemExit('桶名不对')"]
    try:
        await files.ensure()
        check("起不来：说清楚去哪看原因", False)
    except VMError as exc:
        check("起不来：说清楚去哪看原因", "files.log" in str(exc) and "桶名不对" in files.out.read_text())


async def door_tests():
    """容器面板的门：人打开网页才叫醒；旧标签页重连、脚本都不叫醒；开着的页面不拦休眠。"""
    person = b"GET / HTTP/1.1\r\nHost: x\r\nSec-Fetch-Dest: document\r\nCookie: " + SECRET + b"\r\n\r\n"
    script = b"GET /socket.io/ HTTP/1.1\r\nHost: x\r\nSec-Fetch-Dest: empty\r\n\r\n"
    vm, gate, lines, received, _, _ = await rig()
    up, port = free_port(), free_port()

    async def panel(reader, writer):
        received.append(await reader.read(1 << 16))
        writer.write(b"panel")
        await reader.read()
        writer.close()
    await asyncio.start_server(panel, "127.0.0.1", up)
    await PageDoor("dockge", port, up, gate, gate.log).start()

    old_tab = await talk(port, script)
    check("旧标签页重连：答 503，不叫醒", old_tab.startswith(b"HTTP/1.1 503") and vm.starts == 0)
    page = await talk(port, person)
    check("人打开网页：答「正在叫醒」的网页，并且只叫醒一次",
          "正在叫醒计算 VM，".encode() in page and b"text/html" in page and vm.starts == 1)
    await talk(port, person)
    check("醒来途中来问：说正在叫醒，不重复启动", b"X-Vm-State: waking" in await talk(port, script) and vm.starts == 1)
    check("睡着时来的请求一个都没送进 VM，日志里也没有内容", not received and SECRET.decode() not in json.dumps(lines))
    await gate.ensure_awake("test")

    gate.last_traffic = 0
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(person)
    check("醒着时原样转给面板，并刷新活动时间", await reader.read(5) == b"panel" and received == [person] and gate.last_traffic > 0)
    check("面板开着不拦着休眠", await gate.sleep(0) is None and not vm.up)
    writer.close()

    vm.fail = True
    await talk(port, person)
    await asyncio.sleep(0.5)
    check("没叫醒：网页说得清楚", "没能叫醒".encode() in await talk(port, script))
    vm.fail = False
    await talk(port, person)
    await asyncio.sleep(0.5)
    check("刷新就再试一次", gate.is_awake())


blind_test()
guard_tests()
asyncio.run(door_tests())
asyncio.run(files_tests())
asyncio.run(record_tests())
asyncio.run(renew_tests())
asyncio.run(relay_tests())
sys.exit(1 if bad else 0)
