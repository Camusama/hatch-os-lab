#!/usr/bin/env python3
"""HatchOS VM 的文件直接在 R2：挂载什么时候换、沙箱什么时候跟着重启、改动存没存好；收件箱经接口写家目录。
docker 和文件服务都是假的，真的挂载要在页面上走一遍：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/hatch_files_tests.py
"""
import io
import json
import pathlib
import sys
import time
import urllib.error

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-backend/src"), str(ROOT / "services/runtime")]

import homelog  # noqa: E402

from integrations.hatchos import vm, vm_files  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 1 挂载和沙箱
class Docker:
    """两个容器：各自第几次启动、凭证还剩多久。"""

    def __init__(self):
        self.clock, self.files, self.box, self.left_s = 2, 1, 2, 7 * 86400
        self.running, self.flushed, self.did = True, {"left": 0, "failed": 0}, []

    def run(self, *argv, **_):
        self.clock += 1
        if argv[0] == "inspect":
            return json.dumps([{"State": {"Running": self.running, "StartedAt": f"{n:05d}"}} for n in (self.files, self.box)])
        if argv[0] == "restart":
            self.files, self.left_s, self.running = self.clock, 7 * 86400, True
            return self.did.append("重新挂")
        if argv[:2] == ("compose", "restart"):
            self.box = self.clock
            return self.did.append("重启沙箱")
        self.did.append(argv[4])
        return {"ready": str(int(time.time() + self.left_s)), "refresh": "", "flush": json.dumps(self.flushed)}[argv[4]]


docker = vm.docker_cli = vm_files.docker_cli = Docker()
P = vm.HatchOSVM()
P._files._mount.area = type("Area", (), {"ago": 0, "changed_ago": lambda self: self.ago})()
P._sandbox = lambda path, *a, **k: docker.did.append("跑" if path == "/sandbox/exec" else "等它应答") or {"exit": 0, "output": "好"}
P._compose = lambda verb, cell: docker.did.append(verb)
P.is_up = lambda cell: True


def ran():
    docker.did.clear()
    return P.exec("sandbox", "x"), list(docker.did)


check("头一条命令：问一次凭证，列一次目录，跑，等改动存好", ran(), ({"exit": 0, "output": "好"}, ["ready", "refresh", "跑", "flush"]))
P._files._mount.area.ago = 1e9
check("外面没改过：不重复问，也不重新列", ran()[1], ["跑", "flush"])
P._files._mount.area.ago = 0
check("页面上刚改过：先重新列，命令才看得到", ran()[1], ["refresh", "跑", "flush"])
P._files._mount.area.ago = 1e9
docker.flushed = {"left": 1, "failed": 1}
check("没传完：结果照给，另说一声", ran()[0], {"exit": 0, "output": "好", "error": "还有 2 个文件没传完，机器开着时会接着传"})
docker.flushed = {"left": 0, "failed": 0}
docker.files = docker.clock + 1
docker.clock += 1
check("挂载的容器自己重启过：沙箱手里那份作废了，跟着重启再跑", ran()[1], ["ready", "重启沙箱", "等它应答", "跑", "flush"])
docker.left_s, P._files._mounted = 7200, ("", 0)
check("还剩两小时、沙箱开着：先不换，免得打断别的命令", "重新挂" in ran()[1], False)
docker.did.clear()
P.start("sandbox")
check("沙箱停着时剩不到一天就换，换好才启动", [d for d in docker.did if d != "ready"], ["重新挂", "start"])
docker.left_s, P._files._mounted = 60, ("", 0)
check("快到期了：换一份，沙箱跟着重启，再跑", [d for d in ran()[1] if d != "ready"], ["重新挂", "重启沙箱", "等它应答", "跑", "flush"])
docker.running, real = False, docker.run


def broken(*argv, **kw):
    if argv[0] == "restart":
        raise RuntimeError("起不来")
    return real(*argv, **kw)


docker.run = broken
got = ran()
check("挂不上：不跑，照实说没有执行", (got[0]["error"], "跑" in got[1]), ("没有执行：起不来", False))
check("启动时挂不上：报原因，不带着空文件夹启动", (P.start("sandbox"), "start" in docker.did), ("起不来", False))
docker.did.clear()
P.exec("fork-1", "x")
check("复制出来的那几台有自己的盘，不碰这些", docker.did, ["跑"])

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
docker.run, docker.running, docker.left_s, asked, said = real, True, 7 * 86400, [], []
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
