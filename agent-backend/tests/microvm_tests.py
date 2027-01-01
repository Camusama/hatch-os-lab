#!/usr/bin/env python3
"""E2B（机器随用随换，~ 是 R2 上的一块盘）这一端的离线测试。E2B 和管那块盘的服务都是替身：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/microvm_tests.py
那块盘归谁用的规矩在 home_disk_tests.py；真的机器、真的挂载用 tools/machine_check.py 验（docs/microvm-sandbox.md）。
"""
import ast
import datetime as dt
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-backend/src"))
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://secret@127.0.0.1:9/x")
import e2b  # noqa: E402

from agent.compute import cells, computes, forks, providers, vmops
from integrations import provider, rented
from integrations.e2b import vm
from agent.policy import approval, card_rules  # noqa: E402
from integrations.r2 import disk_client, files_client
from agent.subagents import runner as subagents  # noqa: E402
from agent.tools import files as file_tools  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


log = []                       # 先后发生了什么
boxes: dict[str, str] = {}     # 平台上的机器：编号 → running / paused
ghosts: list[str] = []         # 已经删了、名单里还留着的
guests: dict[str, dict] = {}   # 机器 → 里面挂着什么
guest = {"left": 0, "saves": []}
HOME = pathlib.Path(tempfile.mkdtemp())   # 那块盘：换了机器还是它
(HOME / "workspace").mkdir()
(HOME / "skills").mkdir()
slept_for = {"s": 0}           # 停着的机器停了多久
answer = {"code": 0, "out": "ok\n", "err": ""}


class FakeSandbox:
    created: list[dict] = []

    def __init__(self, sandbox_id):
        self.sandbox_id = sandbox_id
        self.commands = types.SimpleNamespace(run=self._run)
        self.files = types.SimpleNamespace(write=lambda path, data, user: log.append(("write", path.rsplit("-", 1)[0], user, data)),
                                           read=lambda path, format, user: [pathlib.Path(path).read_bytes()])
        self.kill = lambda: FakeSandbox.kill(sandbox_id)   # SDK 里同一个名字，类上、实例上都能叫

    @classmethod
    def create(cls, template, **k):
        cls.created.append({"template": template, **k})
        boxes[f"box{len(cls.created)}"] = "running"
        return cls(f"box{len(cls.created)}")

    @classmethod
    def connect(cls, sandbox_id, timeout, **_):
        if sandbox_id not in boxes:
            raise e2b.SandboxNotFoundException("gone")
        boxes[sandbox_id] = "running"
        log.append(("connect", timeout))
        return cls(sandbox_id)

    @staticmethod
    def list(query, **_):
        ended = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=slept_for["s"])
        rows = [types.SimpleNamespace(sandbox_id=i, started_at="", state=types.SimpleNamespace(value="running")) for i in ghosts]
        rows += [types.SimpleNamespace(sandbox_id=i, started_at=i, end_at=ended, state=types.SimpleNamespace(value=s)) for i, s in boxes.items()]
        pages = types.SimpleNamespace(has_next=True)

        def items():
            pages.has_next = False
            return rows
        pages.next_items = items
        return pages

    def is_running(self, request_timeout=None):
        return boxes.get(self.sandbox_id) == "running"

    @staticmethod
    def kill(sandbox_id, **_):
        boxes.pop(sandbox_id, None)

    @staticmethod
    def get_info(sandbox_id, **_):
        if sandbox_id not in boxes:
            raise e2b.SandboxNotFoundException("gone")

    def pause(self, **_):
        log.append(("pause",))
        boxes[self.sandbox_id] = "paused"

    def _run(self, cmd, user, timeout, on_stdout=None, on_stderr=None, **k):
        if user == "root":
            tool = re.search(r"home-disk-\w+\.py (\w+)", cmd)
            log.append((tool[1] if tool else "setup",))
            return types.SimpleNamespace(stdout=self._disk(tool[1]) if tool else "")
        if "hatch-files-" in cmd:   # 真的跑它
            argv = shlex.split(cmd.removeprefix(vm.GUARD))
            done = subprocess.run([sys.executable, ROOT / "services/runner/hatch_files.py", argv[1]], env={"HOME": str(HOME)}, capture_output=True, text=True)
            on_stdout(done.stdout)
            return types.SimpleNamespace(exit_code=0)
        what, *rest = shlex.split(cmd.removeprefix(vm.GUARD))[1:]   # hatch-run go / hear / stop
        log.append(("cmd" if what == "go" else what, rest, user))
        if answer.get("unready"):   # 命令没有跑起来
            code, err = answer["unready"]
            on_stderr(err)
            raise e2b.CommandExitException(stdout="", stderr=err, exit_code=code, error=None)
        said = [{"out": answer["out"], "at": len(answer["out"].encode())}, {"err": answer["err"], "at": len(answer["err"].encode())}]
        lines = [json.dumps(line) for line in said if "" not in line.values()]
        if what == "go" and answer.get("cut"):   # 断在半行
            answer["cut"]()
            on_stdout("登录脚本的闲话\n" + "\n".join(lines) + '\n{"out": "断在')
            raise e2b.TimeoutException("reset")
        end = {"end": answer.get("end", "exit"), "code": answer["code"], "cut": False}
        for piece in ("\n".join(lines if what == "go" else [])[:9], "\n".join(lines if what == "go" else [])[9:] + "\n", json.dumps(end) + "\n"):
            on_stdout(piece)   # 一行会分几段到
        return types.SimpleNamespace(exit_code=0)


    def _disk(self, action):
        here = guests.setdefault(self.sandbox_id, {"volume": "", "generation": 0, "expires_at": 0, "fine": True})
        if action in ("attach", "renew"):
            here.update(volume="v", generation=disk.generation, expires_at=time.time() + 24 * 3600, fine=True)
        if action == "up":
            here["fine"] = True
        return json.dumps({"status": here, "publish": {"left": guest["left"]}, "saves": guest["saves"]}.get(action, ""))


class FakeDisk:
    """登记这块盘归谁的那个服务。"""
    machine, generation, down = "", 0, False

    def look(self):
        if self.down:
            raise files_client.FilesError(502, "down")
        return {"volume": "v", "machine": self.machine, "generation": self.generation, "host": "acct.r2.example"}

    def claim(self, machine, force=False):
        log.append(("claim", machine, force))
        if self.machine not in ("", machine) and not force:
            raise files_client.Conflict(409, "disk is used by another machine")
        self.generation += self.machine != machine
        self.machine = machine
        return {"generation": self.generation, **self.renew(machine)}

    def renew(self, machine):
        return {"secret_access_key": "TEMP", "expires_at": time.time() + 24 * 3600}

    def attached(self, generation):
        log.append(("attached", generation))


fake = types.SimpleNamespace(**{n: getattr(e2b, n) for n in dir(e2b) if n.endswith("Exception")}, Sandbox=FakeSandbox,
                             SandboxQuery=lambda metadata: metadata, Template=types.SimpleNamespace(exists=lambda *a, **k: True))
vm._e2b = lambda: fake
disk = disk_client.e2b_home = FakeDisk()
P = vm.E2BVM()
steps = lambda: [e[0] for e in log]  # noqa: E731


def run(cmd="ls", timeout=15):
    log.clear()
    return P.exec("sandbox", cmd, timeout=timeout)


# ---- 1 没配好说哪里没配好
check("没有 key", P.missing(), "未配置：还没有填 E2B 的 API key")
os.environ["E2B_API_KEY"] = "test-key"
check("配好了", P.missing(), "")
disk.down = True
check("管家目录的服务不在：不让选", P.missing(), "管它家目录的服务没有响应")
disk.down = False


def refused(*_a, **_k):
    raise e2b.AuthenticationException("bad")


fake.Template.exists, real_exists = refused, fake.Template.exists
check("key 不对", P.missing(), "未配置：E2B 不认这个 API key")
fake.Template.exists = real_exists

# ---- 2 第一条命令：建机器、挂家目录、跑、传完
check("还没有机器", P.state("sandbox"), "absent")
r = run("echo hi")
made = FakeSandbox.created[0]
check("建的时候就限好出网：白名单加 R2，其余全拒，不给 DNS",
      (made["network"]["allow_out"][-1], made["network"]["deny_out"], made["network"]["dns_servers"]), ("acct.r2.example", ["0.0.0.0/0"], []))
check("闲置是停下，不是删掉；别的请求叫不醒它", made["lifecycle"], {"on_timeout": "pause", "auto_resume": False})
gate = ast.parse((ROOT / "services/egressgate/app.py").read_text())
listed = next(n.value for n in ast.walk(gate) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.count(",") > 3 and "pypi.org" in n.value)
check("和 HatchOS VM 用同一份白名单", set(listed.replace(" ", "").split(",")), set(rented.EGRESS_ALLOW.split(",")))
DISK_STEPS = ("status", "claim", "attach", "attached", "renew", "up", "cmd", "publish", "detach")
steps = lambda: [e[0] for e in log if e[0] in (*DISK_STEPS, "connect", "pause", "hear", "stop", "save", "restore")]  # noqa: E731
check("先登记归它用、挂上再跑，跑完等传完", steps(), ["status", "claim", "attach", "attached", "cmd", "publish"])
check("用户的命令不是 root 跑的，时限交给机器里看着它的那个程序", [(e[2], e[1][1:]) for e in log if e[0] == "cmd"], [("user", ["15", "bash", "-lc", "echo hi"])])
check("凭证只写进 root 才进得去的地方", {(e[1], e[2]) for e in log if e[0] == "write" and "TEMP" in e[3]}, {("/opt/hatch/given", "root")})
check("结果的样子和别的端一样", (r["exit"], r["output"], r["timed_out"], r["truncated"], "error" in r), (0, "ok\n", False, False, False))
run()
check("之后的命令不再重新挂", steps(), ["connect", "cmd", "publish"])
other = vm.E2BVM()
log.clear()
other.exec("sandbox", "ls")
check("后台的另一个副本：认得出已经挂好，不重新挂（不会停掉后台程序）", ("status" in steps(), "attach" in steps(), len(FakeSandbox.created)), (True, False, 1))
mine = guests[P._main]
mine["expires_at"] = time.time() + 60
P._not_ready()
run()
check("凭证快到期就地换一份，不重新挂", [s for s in steps() if s in ("renew", "attach")], ["renew"])
mine["fine"] = False
P._not_ready()
run()
check("挂载程序崩了：原地重新挂", [s for s in steps() if s in ("up", "attach")], ["up"])
disk.machine, real_holder = "someone-alive", disk.machine
boxes["someone-alive"] = "running"
P._not_ready()
log.clear()
try:
    P.exec("sandbox", "ls")
    check("盘还挂在另一台活着的机器上：不抢", False)
except RuntimeError as exc:
    check("盘还挂在另一台活着的机器上：不抢，命令不跑", ("另一台机器" in str(exc), "cmd" in steps(), "claim" in steps()), (True, False, False))
del boxes["someone-alive"]
run()
check("查实那台没了：接过来，进一代", ([e[2] for e in log if e[0] == "claim"], disk.machine), ([True], real_holder))

# ---- 3 失败要说清楚
answer.update(code=7, err="bad\n")
r = run()
check("退出码和报错原样给", (r["exit"], r["stderr"], "error" in r), (7, "bad\n", False))
answer.update(code=0, err="", out="x" * 9000)
r = run()
check("太长就截断并说明", (len(r["stdout"]), r["truncated"]), (8000, True))
answer.update(out="", code=None, end="timeout")
r = run(timeout=3)
check("到时限", (r["exit"], r["timed_out"], r["error"]), (None, True, "timeout after 3s"))
answer.update(out="前半\n", code=0, end="exit", cut=lambda: None)
heard = []
log.clear()
r = P.exec("sandbox", "ls", run_id="r1", tell=heard.append)
check("连接断在半路：不重跑，从听到的地方接着听", (r["exit"], r["stdout"], "error" in r, heard, [e[:2] for e in log if e[0] in ("cmd", "hear")]),
      (0, "前半\n", False, ["前半\n"], [("cmd", ["r1", "15", "bash", "-lc", "ls"]), ("hear", ["r1", "7", "0"])]))
answer["end"] = "lost"
r = run()
check("看着它的程序也没了：说结果不明，不重跑", ("没有重跑" in r["error"], steps().count("cmd")), (True, 1))
answer["end"] = "unknown"
check("断在命令送到之前：说没有跑", "命令没有跑" in run()["error"])
del answer["cut"]
answer["end"] = "stopped"
check("停：只停这一条，说停下了", (P.stop_command("sandbox", "r1"), [e[1] for e in log if e[0] == "stop"], run()["error"]), (True, [["r1"]], provider.STOPPED))
answer["end"] = "exit"
check("已经跑完的：不说是我们停的", P.stop_command("sandbox", "r1"), False)
P.stop("sandbox")
check("机器睡着：不为了停一条命令叫醒它", (log.clear(), P.stop_command("sandbox", "r1"), steps(), P.state("sandbox")), (None, False, [], "sleeping"))
guest["left"] = 2
check("没传完就说没传完，不当成功", "还有 2 块没传完" in run()["error"])
guest["left"] = 0
for unready in ((97, rented.NOT_READY), (127, "not found")):
    answer["unready"] = unready
    try:
        run()
        tried = 0
    except rented.NotStarted:
        tried = steps().count("cmd")
    check(f"机器没准备好（{unready[1][:9]}）：命令没跑过，才敢准备好再来一次", tried, 2)
del answer["unready"]
answer.update(code=0, err="", out="ok\n")
boxes.clear()
run()
check("机器被删了：再建一台接着用", (len(FakeSandbox.created), "attach" in steps()), (2, True))
boxes.clear()
ghosts.append("dead")
made_before = len(FakeSandbox.created)
check("刚删掉的还留在名单里：不去连它，新建的那台也不扔", (run()["exit"], len(FakeSandbox.created) - made_before, len(boxes)), (0, 1, 1))
ghosts.clear()
boxes.clear()
check("两条命令之间换过一台：只说一次", ("replaced" in run(), "replaced" in run()), (True, False))
answer.update(cut=boxes.clear, out="1\n2\n")
r = run()
check("跑到一半机器没了：说的是断了，不冒充超时，已有输出留着，不重跑",
      (r.get("lost"), r["timed_out"], r["stdout"], r["error"], steps().count("cmd")), (True, False, "1\n2\n", "机器在命令跑到一半时没了", 1))
del answer["cut"]
answer["out"] = "ok\n"
r = run()
check("下一条在新的一台里跑，不再重复说断过", (r["exit"], "lost" in r, "replaced" in r), (0, False, False))

# ---- 4 睡、醒、换一台、留底
log.clear()
check("睡：先传完再停", (P.stop("sandbox"), [s for s in steps() if s in ("publish", "pause")], P.state("sandbox")), (None, ["publish", "pause"], "sleeping"))
before, old, generation = len(FakeSandbox.created), P._main, disk.generation
run()
check("停得不久：叫醒同一台", (P._main, len(FakeSandbox.created)), (old, before))
P.stop("sandbox")
slept_for["s"], P._used_at = vm.RETIRE_S + 60, 0.0
log.clear()
run()
check("停了几个小时：卸下来、删掉，新的一台接上同一个 ~", ("detach" in steps(), old in boxes, len(FakeSandbox.created) - before, disk.generation - generation), (True, False, 1, 1))
slept_for["s"] = 0
old = P._main
log.clear()
P.renew("sandbox")
check("换一台：先传完卸下，再建新的", ([s for s in steps() if s in ("detach", "attach")], old in boxes, len(boxes)), (["detach", "attach"], False, 1))
log.clear()
made = P.checkpoint("sandbox", "动刀前")
P.restore("sandbox", made["id"])
check("留底和退回都在那块盘里做", [s for s in steps() if s in ("save", "restore")], ["save", "restore"])
try:
    P.restore("sandbox", "x; rm -rf /")
    check("编号乱写不送进机器", False)
except ValueError:
    check("编号乱写不送进机器", True)
shelf = P.files("sandbox")
shelf.write("workspace/a/b.txt", "一", new=True)
check("看和改文件：真的在 ~ 里", ((HOME / "workspace/a/b.txt").read_text(), shelf.read("workspace/a/b.txt")["content"], shelf.raw("workspace/a/b.txt").read().decode()), ("一",) * 3)
log.clear()
P.save_skill("sandbox", "hi.py", "print(1)")
check("存技能：改完等它传到 R2", ("publish" in steps(), P.skills("sandbox")), (True, [{"name": "hi.py", "bytes": 8}]))
log.clear()
check("跑技能（名字不带后缀）", (P.run_skill("sandbox", "hi", "a b")["exit"], [e[1][-1] for e in log if e[0] == "cmd"]), (0, ["python3 -P /skills/hi.py a b"]))

# ---- 5 接进助手：认端、审批、文件工具
providers.e2b = lambda: P
providers._checked.clear()
check("端名找得到它，不落到别的端", providers.machine_of("microvm"), (P, "sandbox"))
P.stop("sandbox")
marks = []


class Conn:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, args=()): marks.append(args)


real_connect, cells.db.connect = cells.db.connect, lambda *a, **k: Conn()
check("动手前叫醒它，只标它自己那一行", (forks.awake("microvm"), P.state("sandbox"), marks), (None, "running", [("waking", "microvm"), ("microvm", "waking")]))
cells.db.connect = real_connect
text = vmops.content_of("sandbox_checkpoint_restore", {"checkpoint_id": "x"}, "microvm")
check("在 HatchOS VM 批过的，到 E2B 要重新批，卡上写明在哪", (text != vmops.content_of("sandbox_checkpoint_restore", {"checkpoint_id": "x"}), card_rules.place_of(text)), (True, "microvm"))
check("跑命令的卡也写明", card_rules.place_of(approval.action_content("sandbox_exec", {"cmd": "ls"}, "microvm")), "microvm")
now = {"at": "microvm"}
computes.current = lambda: now["at"]
check("机器没了文件还在", P.files_apart("sandbox"))
check("/workspace 指这条对话的那台", [file_tools._own_machine(p) for p in ("/workspace/a", "memory/a")], [{"area": "microvm"}, {}])
check("路径在几端都一个样", [file_tools._place(p, at) for at in ("microvm", "cloud", "sandbox") for p in ("/workspace", "/workspace/a/b", "/skills/x.py", "notes/a")],
      [x for at in ("microvm", "cloud", "sandbox") for x in ((at, "workspace"), (at, "workspace/a/b"), (at, "skills/x.py"), ("home", "notes/a"))])
check("两端同名的文件，批一端不等于批了另一端", file_tools._named("/workspace/a", "microvm") != file_tools._named("/workspace/a", "sandbox"))
now["at"] = "cloud"
check("Sprites 也一样，指它自己那一处", file_tools._own_machine("/workspace/a"), {"area": "cloud"})
now["at"] = "sandbox"
check("main 指 HatchOS VM 那台", (file_tools._own_machine("/workspace/a"), computes.pin_env("main")), ({"area": "sandbox"}, {"env": "main"}))
now["at"] = "host"
check("当初派到的那一端已经去掉：说清楚，不落到别处", "已经去掉" in computes.pin_env())
now["at"] = "microvm"
check("不能复制一台，先说清楚，不让用户白批", "不能复制" in (forks.precheck("", "microvm") or ""))
check("派出去的任务知道自己在哪", "E2B" in subagents._task_message("t", "", "microvm"))
check("各端的名字", list(computes.LABEL.values()), ["E2B", "Sprites", "HatchOS（Sprites）", "HatchOS VM"])

print("失败", BAD, flush=True)
os._exit(bool(BAD))
