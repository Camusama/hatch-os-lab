#!/usr/bin/env python3
"""HatchOS VM 的家目录是 R2 上的一块盘：什么时候挂、沙箱什么时候跟着重启、改动存没存好；收件箱经接口写「你的文件」。
docker 和登记都是假的，真的挂载用 tools/machine_check.py sandbox 验：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/hatchos_disk_tests.py
"""
import io
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import urllib.error

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-backend/src"), str(ROOT / "services/runtime")]

import homelog  # noqa: E402

from integrations.hatchos import vm, vm_disk  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 1 挂盘的容器和沙箱
HOME = pathlib.Path(tempfile.mkdtemp())
for top in ("workspace", "skills"):
    (HOME / top).mkdir()


class Docker:
    """两个容器：各自第几次启动，盘挂着哪一代、凭证还剩多久。"""

    def __init__(self):
        self.clock, self.mounter, self.box = 2, 1, 2
        self.running, self.made, self.left, self.did = True, False, 0, []
        self.disk = None

    def run(self, *argv, stdin=None, save_to=None, **_):
        self.clock += 1
        home = "hatch-home" in argv[-1]
        if argv[0] == "ps":
            return "编号" if (self.running if home else self.made) else ""
        if argv[0] == "inspect":
            return f"{self.mounter if home else self.box:05d}"
        if argv[:2] == ("compose", "up"):
            self.mounter, self.running = self.clock, True
            return self.did.append("起挂盘的容器")
        if argv[:2] == ("compose", "create"):
            self.made = True
            return self.did.append("建沙箱")
        if argv[:2] == ("compose", "restart"):
            self.box = self.clock
            return self.did.append("重启沙箱")
        if "hatch-sandbox" in argv:   # 看和改文件的小程序，真的跑它
            self.did.append("看改文件")
            return subprocess.run([sys.executable, *argv[argv.index("-I"):]], input=stdin, env={"HOME": str(HOME)}, capture_output=True, check=True).stdout.decode()
        if "tar" in argv:
            return self.did.append(("打包", argv[argv.index("-C") + 1]))
        return self._tool(argv[-1])

    def _tool(self, command):
        if "/machine" in command:
            return "这台\n"
        tool = re.search(r"home-disk-\w+\.py (\w+)", command)
        if not tool:
            return ""
        self.did.append(tool[1])
        if tool[1] in ("attach", "renew"):
            self.disk = {"volume": "v", "generation": registry.generation, "expires_at": time.time() + 86400, "fine": True}
        if tool[1] == "up":
            self.disk["fine"] = True
        return json.dumps({"status": self.disk, "publish": {"left": self.left}, "saves": []}.get(tool[1], ""))


class Registry:
    machine, generation = "", 0

    def look(self): return {"volume": "v", "machine": self.machine, "generation": self.generation}
    def renew(self, machine): return {"expires_at": time.time() + 86400}
    def attached(self, generation): pass

    def claim(self, machine, force=False):
        assert force or self.machine in ("", machine), "没查实就抢"
        self.generation += self.machine != machine
        self.machine = machine
        return {"generation": self.generation, **self.renew(machine)}


registry = Registry()
docker = vm.docker_cli = vm_disk.docker_cli = Docker()
P = vm.HatchOSVM()
P._home._disk.disk = registry
P._sandbox = lambda path, *a, **k: docker.did.append("跑" if path == "/sandbox/exec" else "等它应答") or {"exit": 0, "output": "好"}
P._compose = lambda verb, cell: docker.did.append(verb)
P.is_up = lambda cell: True


def ran():
    docker.did.clear()
    return P.exec("sandbox", "x"), list(docker.did)


check("头一次启动：先挂好盘，再建沙箱、起沙箱", (P.start("sandbox"), docker.did), (None, ["status", "attach", "建沙箱", "start"]))
docker.box = docker.clock = docker.clock + 1
check("之后的命令：不重复问，跑完等改动传完", ran(), ({"exit": 0, "output": "好"}, ["跑", "publish"]))
docker.left = 3
check("没传完：结果照给，另说一声", ran()[0], {"exit": 0, "output": "好", "error": "还有 3 块没传完，机器开着时会接着传"})
docker.left = 0
docker.mounter = docker.clock = docker.clock + 1
check("挂盘的容器自己重启过：沙箱手里那份作废了，跟着重启再跑", ran()[1], ["status", "重启沙箱", "等它应答", "跑", "publish"])
P._home._disk.forget()
docker.disk["expires_at"] = time.time() + 60
check("凭证快到期：就地换新的，不打断沙箱", ran()[1], ["status", "renew", "跑", "publish"])
P._home._disk.forget()
docker.disk["fine"] = False
check("挂载坏了：原地重新挂，沙箱跟着重启", ran()[1], ["status", "up", "重启沙箱", "等它应答", "跑", "publish"])
docker.running = False
check("挂盘的容器没开：先起它", ran()[1][:2], ["起挂盘的容器", "status"])
registry.machine = "上一台"
P._home._disk.forget()
check("缓存盘换过、编号变了：接过来，进一代", (ran()[1][:2], registry.machine, registry.generation), (["status", "attach"], "这台", 2))
real = docker.run


def broken(*argv, **kw):
    if "exec" in argv and "hatch-home" in argv:
        raise RuntimeError("挂不上")
    return real(*argv, **kw)


docker.run = broken
P._home._disk.forget()
got = ran()
check("挂不上：不跑，照实说没有执行", (got[0]["error"], "跑" in got[1]), ("没有执行：挂不上", False))
docker.did.clear()
check("启动时挂不上：报原因，不带着空文件夹启动", (P.start("sandbox"), "start" in docker.did), ("挂不上", False))
docker.run = real
docker.did.clear()
P.exec("fork-1", "x")
check("复制出来的那几台有自己的盘，不碰这些", docker.did, ["跑"])
P.exec("sandbox", "x")

files = P.files("sandbox")
docker.did.clear()
made = files.write("workspace/长.txt", "长" * 50_000)
check("写很长的文件：内容从标准输入给，写完等它传完", (docker.did, (HOME / "workspace/长.txt").stat().st_size), (["看改文件", "publish"], 150_000))
docker.did.clear()
check("读回来版本对得上，只看不等传", (files.read("workspace/长.txt")["sha256"], docker.did), (made["sha256"], ["看改文件"]))
P.save_skill("sandbox", "hi.py", "print(1)")
check("技能就是 ~/skills 里的文件", P.skills("sandbox"), [{"name": "hi.py", "bytes": 8}])
docker.did.clear()
made = P.checkpoint("sandbox", "动手前")
P.restore("sandbox", made["id"])
check("留底和退回都在盘里做", [d for d in docker.did if d != "status"], ["save", "restore"])
vm.vm_copy.copy = lambda handle, package: docker.did.append(("复制", handle))
docker.did.clear()
P.fork("sandbox", "hatch-sandbox-1")
P.fork("sandbox", "hatch-sandbox-2", made["id"])
check("复制一台：抄现在的，或者那份留底", docker.did, [("打包", "/opt/hatch/home/volume/home"), ("复制", "hatch-sandbox-1"),
      ("打包", f"/opt/hatch/home/volume/saves/{made['id']}"), ("复制", "hatch-sandbox-2")])

# ---- 2 收件箱
store, clash = {}, []


def call(path, body=None):
    def no(code):
        return urllib.error.HTTPError(path, code, "", {}, io.BytesIO())
    if body is None:
        name = path.split("=")[1]
        if name not in store:
            raise no(404)
        return {"content": store[name], "sha256": str(hash(store[name])), "truncated": False, "binary": False}
    if path == "/move":
        store[body["to"]] = store.pop(body["path"])
        return {}
    if clash:
        store[body["path"]] = store.get(body["path"], "") + clash.pop()
    now = store.get(body["path"])
    if body["must_be_new"] and now is not None or body["expected_sha256"] and body["expected_sha256"] != str(hash(now)):
        raise no(409)
    store[body["path"]] = body["content"]
    return {}


homelog._call = call
check("还没有记录：是空的，不是出错", homelog.read("inbox.log"), [])
homelog.append("inbox.log", {"message_id": "a"})
clash.append('{"message_id": "别处写的"}\n')
homelog.append("inbox.log", {"message_id": "b"})
check("写的时候被别人抢先：重读再写，两条都在", [m["message_id"] for m in homelog.read("inbox.log")], ["a", "别处写的", "b"])
homelog.KEEP_BYTES = 150
homelog.append("inbox.log", {"message_id": "c" * 60})
check("太长就收起来另起一份，旧的还在", (len(homelog.read("inbox.log")), len(store)), (1, 2))


# ---- 边跑边听：一趟一趟地问，断了接着听，不重跑
asked, said = [], []
answers = []


def answer(path, cell, body=None, timeout=15):
    asked.append((path.rsplit("/", 1)[1], body.get("at")))
    return answers.pop(0)


P._sandbox = answer
real_sleep, vm.time.sleep = vm.time.sleep, lambda s: None


def told(*rows):
    answers[:], asked[:], said[:] = rows, [], []
    r = P.exec("sandbox", "x", run_id="r1", tell=said.append)
    return r, list(asked), "".join(said)


DONE = {"running": False, "more": "二", "at": 6, "exit": 0, "output": "一二"}
check("接着听到结束，结果里不带多余的", told({"running": True, "more": "一", "at": 3}, DONE),
      ({"exit": 0, "output": "一二"}, [("exec", None), ("output", 3)], "一二"))
check("听到一半连接断了：从断的地方接着听", told({"running": True, "more": "一", "at": 3}, {"error": "502", "status": 502}, DONE)[1:],
      ([("exec", None), ("output", 3), ("output", 3)], "一二"))
check("沙箱重启过，编号没了：说断了", told({"running": True, "more": "", "at": 0}, {"error": '404 {"error": "no such run"}', "status": 404})[0]["lost"])
check("明确不让跑：原样说，不再问", told({"error": "没批", "status": 403})[:2], ({"error": "没批", "status": 403}, [("exec", None)]))
P.is_up = lambda cell: False
check("沙箱不在了：说断在半路", told({"error": "连不上"})[0], {"error": "沙箱在命令跑到一半时断了", "lost": True})
check("沙箱没开：不为了停一条命令去叫醒", (P.stop_command("sandbox", "r1"), len(asked)), (False, 1))
vm.time.sleep = real_sleep

print("\n失败", BAD)
sys.exit(bool(BAD))
