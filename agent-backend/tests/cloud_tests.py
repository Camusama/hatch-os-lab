#!/usr/bin/env python3
"""云端（Sprites）的离线测试：假的云端接口按官方 OpenAPI（2026-12-01）的事件格式应答，命令在临时文件夹里真跑。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/cloud_tests.py
测不到的：真机器的睡醒、出网规则真的拦不拦。那些在真账号上验。"""
import atexit
import functools
import http.server
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))
TMP = pathlib.Path(tempfile.mkdtemp()).resolve()
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://secret@127.0.0.1:9/x", SPRITES_TOKEN="")
from integrations import provider, rented
from integrations.sprites import sprites_client
from agent.compute import computes, forks, providers, vmops
from integrations.sprites import shell, vm  # noqa: E402
from agent.policy import approval, card_rules  # noqa: E402
from integrations.r2 import files_client  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def raises(fn) -> str:
    try:
        fn()
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    return ""


# ---- 假云端。每台机器一个文件夹；命令里的 /workspace 换成它
boxes, calls, faults = {}, [], {}
(TMP / "bin").mkdir()
for tool in ("chown", "mountpoint"):
    (TMP / "bin" / tool).write_text("#!/bin/sh\nexit 0\n")
    (TMP / "bin" / tool).chmod(0o755)
shell.WORKDIR = "/@w"
shutil.copy(ROOT / "services/runner/hatch_run.py", TMP / "bin/hatch-run")   # 真的跑它
(TMP / "bin/hatch-run").chmod(0o755)


class Files:
    """存储服务的替身：这台机器的文件夹就当是 R2 里的那个目录。"""
    kept, ago = {}, 9999.0
    here = property(lambda _s: boxes["hatch-sbx-main"]["dir"])

    def mount(self, ttl_s):
        return {"endpoint": "https://acct.r2.example", "bucket": "b", "prefix": "p", "access_key_id": "i", "secret_access_key": "TEMP", "session_token": "t",
                "expires_at": int(time.time()) + ttl_s}

    def changed_ago(self): return self.ago

    def checkpoint(self, name):
        cid = f"17988000{len(self.kept):05d}-abcdef"
        self.kept[cid] = (name, shutil.copytree(self.here, TMP / cid))
        return {"id": cid, "name": name}

    def checkpoints(self): return [{"id": k, "name": v[0]} for k, v in self.kept.items()]

    def restore_checkpoint(self, cid):
        if cid not in self.kept:
            raise files_client.FilesError(404, "no such checkpoint")
        shutil.rmtree(self.here)
        shutil.copytree(self.kept[cid][1], self.here)
        return {"restored": cid}

    def checkpoint_archive(self, cid):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:gz") as tar:
            tar.add(self.kept[cid][1], ".")
        return out.getvalue()


files_client.cloud = files_client.AREAS["cloud"] = Files()
guest = {"until": 0, "tools": False}   # 机器里的挂载工具


def as_root(command: str) -> str | None:
    """机器里要 root 的那些：不在这台电脑上真跑。→ 输出；None 是普通命令，照常在临时文件夹里跑。"""
    if "hatch-fs ready" in command:
        return str(int(guest["until"]))
    if "hatch-fs mount" in command:
        guest["until"] = time.time() + 12 * 3600
        return ""
    if "hatch-fs flush" in command:
        return json.dumps({"left": 0, "failed": 0})
    if "apt-get" in command:
        guest["tools"] = True
        return ""
    return None if "/@w" in command else ""


class Cloud(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def reply(self, code, *rows):
        raw = "".join(json.dumps(r) + "\n" for r in rows).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_any(self):
        url = urllib.parse.urlparse(self.path)
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        parts = [urllib.parse.unquote(p) for p in url.path.removeprefix("/v1/").split("/")]
        name, op = (parts[1] if len(parts) > 1 else ""), "/".join(parts[2:])
        body = json.loads(raw) if raw and op != "fs/write" else {}
        calls.append((self.command, name, op, body))
        if self.headers["Authorization"] != "Bearer good" or self.headers["Sprites-Api-Version"] != "2026-12-01":
            return self.reply(401, {"error": {"code": "unauthorized", "message": "bad token", "details": {}, "request_id": None}})
        if op in faults:
            return self.reply(*faults[op])
        if self.command == "POST" and not name:
            if body["name"] in boxes:
                return self.reply(409, {"error": "taken", "code": "already_exists"})
            boxes[body["name"]] = {"dir": pathlib.Path(tempfile.mkdtemp(dir=TMP)), "rules": [], "status": "cold", "cps": {}, "made": body}
            return self.reply(201, {"name": body["name"], "status": "cold"})
        if name not in boxes:
            return self.reply(404, {"error": {"code": "not_found", "message": "no", "details": {}, "request_id": None}})
        box = boxes[name]
        moved = {rented._RUN_PATH: f"{TMP}/bin/hatch-run", "/@w": str(box["dir"]), "/workspace": str(box["dir"]), "/tmp/hatch-": f"{TMP}/draft-", "/run/hatch": f"{TMP}/run", "/var/cache/hatch": f"{TMP}/cache"}   # 别真碰这台电脑的这些地方
        real = lambda text: functools.reduce(lambda t, d: t.replace(d, moved[d]), moved, text)  # noqa: E731
        if self.command == "DELETE":
            del boxes[name]
            return self.reply(200, {"ok": True})
        if op == "" and self.command == "PUT":
            box["cap"] = body["spend_limit"]["amount_cents"]
            return self.reply(200, {"name": name})
        if op == "":
            return self.reply(200, {"name": name, "status": box["status"]})
        if op == "policy/network":
            if self.command == "POST":
                box["rules"] = body["rules"]
            return self.reply(200, {"rules": box["rules"]})
        if op == "fs/write":
            path = pathlib.Path(real(urllib.parse.parse_qs(url.query)["path"][0]))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            return self.reply(200, {"ok": True})
        if op == "exec":
            box["status"] = "running"
            if body.get("user") == "root" and body["argv"][:2] == ["sh", "-c"]:
                said, missing = as_root(body["argv"][2]), "command -v rclone" in body["argv"][2] and not guest["tools"]
                if said is not None:
                    return self.reply(200, {"type": "stdout", "data": said}, {"type": "exec", "exit_status": int(missing)})
            try:
                p = subprocess.run([sys.executable if a == "python3" else real(a) for a in body["argv"]], cwd=real(body["dir"]), capture_output=True,
                                   text=True, timeout=body["timeout_ms"] / 1000, env={"PATH": f"{TMP}/bin:/usr/bin:/bin", "HOME": str(box["dir"]), "HATCH_RUNS": f"{TMP}/runs"})
            except subprocess.TimeoutExpired as exc:
                return self.reply(200, {"type": "exec_status"}, {"type": "stdout", "data": (exc.stdout or b"").decode()},
                                  {"type": "error", "error": {"code": "exec_timeout", "message": "killed", "details": {}, "request_id": None}})
            return self.reply(200, {"type": "exec_status"}, {"type": "stdout", "data": p.stdout}, {"type": "stderr", "data": p.stderr},
                              {"type": "exec", "exit_status": p.returncode, "stdout": p.stdout, "stderr": p.stderr})
        if op == "suspend":
            box["status"] = "suspended"
            return self.reply(200, {"type": "sprite_status"}, {"type": "sprite_stopped", "status": "suspended", "mode": "suspend"})
        if op == "start":
            box["status"] = "running"
            return self.reply(200, {"type": "sprite_resumed"})
        if op == "checkpoint":
            cid = f"v{len(box['cps']) + 1}"
            shutil.copytree(box["dir"], TMP / f"{name}-{cid}")
            box["cps"][cid] = body.get("comment", "")
            return self.reply(200, {"type": "info", "data": "saving"}, {"type": "info", "data": f"  ID: {cid}"})
        if op == "checkpoints":
            return self.reply(200, [{"id": k, "comment": v, "create_time": "2026-12-29T00:00:00Z"} for k, v in box["cps"].items()])
        if op == "restore" and box["status"] != "running":   # 真机睡着时恢复不了
            return self.reply(503, {"error": "asleep", "code": "sprite_unavailable"})
        if op in ("restore", "fork"):
            if body["id"] not in box["cps"]:
                return self.reply(200, {"type": "error", "code": "checkpoint_not_found", "error": "no such checkpoint"})
            into = box["dir"] if op == "restore" else pathlib.Path(tempfile.mkdtemp(dir=TMP))
            shutil.rmtree(into)
            shutil.copytree(TMP / f"{name}-{body['id']}", into)
            if op == "restore":
                return self.reply(200, {"type": "restore"})
            boxes[body["new_sprite_name"]] = {"dir": into, "rules": box["rules"], "status": "cold", "cps": {}}
            return self.reply(200, {"type": "fork", "sprite_name": body["new_sprite_name"]})
        self.reply(404, {"error": "unknown"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cloud)
threading.Thread(target=server.serve_forever, daemon=True).start()
sprites_client.API = f"http://127.0.0.1:{server.server_port}/v1"

# ---- 1 没配好
P = vm.SpritesVM()
providers.sprites = lambda: P
check("没填令牌：未配置", P.missing(), "未配置：还没有填 Sprites 的访问令牌")
check("没填令牌：执行层不跑，也不落到别的端", "未配置" in vmops.execute("cloud", "ls", None)["error"])
os.environ["SPRITES_TOKEN"] = "wrong-secret"
check("令牌不对：照实说，不露令牌", P.missing(), "未配置：Sprites 不认这个访问令牌")
real_api, sprites_client.API = sprites_client.API, "http://127.0.0.1:9/v1"
check("连不上不说成未配置", P.missing(), "Sprites 没有响应")
sprites_client.API = real_api
os.environ["SPRITES_TOKEN"] = "good"
check("令牌对、机器还没建：可以选", (P.missing(), P.state("sandbox")), ("", "absent"))

# ---- 2 建机与执行
calls.clear()
r = P.exec("sandbox", "echo hi; echo oops >&2; exit 3")
check("命令真跑，两路分开，退出码原样", (r["stdout"], r["stderr"], r["exit"], r["timed_out"]), ("hi\n", "oops\n", 3, False))
box = boxes["hatch-sbx-main"]
ops = [(m, op) for m, _n, op, _b in calls]
check("先上出网规则和花费上限，才第一次开机", (box["made"]["start"], ops.index(("POST", "policy/network")) < ops.index(("POST", "exec")), box["cap"]), (False, True, 500))
check("装挂载工具时临时放行的下载源，装完收回；只多放行 R2", (guest["tools"], box["rules"]), (True, vm.egress_rules("acct.r2.example")))
check("最后一条规则是全拒", box["rules"][-1], {"domain": "*", "action": "deny"})
gate = re.search(r'"EGRESS_ALLOW",\s*((?:"[^"]*"\s*)+)\)', (ROOT / "services/egressgate/app.py").read_text())
check("白名单和本机出口门同一份", "".join(re.findall(r'"([^"]*)"', gate[1])), vm.EGRESS_ALLOW)
box["rules"] = []
P._ready.clear()
P.exec("sandbox", "true")
check("规则被人撤了：跑命令前补回去", box["rules"], vm.egress_rules("acct.r2.example"))
P._ready.clear()
faults["policy/network"] = (503, {"error": "down", "code": "control_plane_unavailable"})
calls.clear()
check("规则查不到：不跑", ("control_plane_unavailable" in raises(lambda: P.exec("sandbox", "touch ran")), [c for c in calls if c[2] == "exec"]), (True, []))
box_ = boxes.pop("hatch-sbx-main")
check("建到一半上不了规则：把机器删掉", (bool(raises(lambda: P.exec("sandbox", "true"))), "hatch-sbx-main" in boxes), (True, False))
faults.clear()
boxes["hatch-sbx-main"] = box = box_

r = P.exec("sandbox", "echo part; sleep 5; echo never > late", timeout=1)
check("到时限真停掉，已有的输出留着", (r["timed_out"], r["exit"], r["stdout"], (box["dir"] / "late").exists()), (True, None, "part\n", False))
r = P.exec("sandbox", "head -c 20000 /dev/zero | tr '\\0' x")
check("输出太长：截断并写明", (len(r["stdout"]), r["truncated"]), (8000, True))
check("超过单个参数上限的命令改走脚本文件", P.exec("sandbox", "echo start #" + "x" * 9000)["stdout"], "start\n")
faults["exec"] = (200, {"type": "exec_status"}, {"type": "stdout", "data": "half"}, {"type": "error", "error": {"code": "exec_stream_lost", "message": "", "details": {}, "request_id": None}})
calls.clear()
check("断线：说是断了，这一层不重跑", (raises(lambda: shell.ask("hatch-sbx-main", ["true"])), len(calls)), ("Cut: 和 Sprites 的连接断了", 1))
faults["exec"] = (403, {"error": {"code": "sprite_spend_limit_reached", "message": "x", "details": {}, "request_id": None}})
check("到花费上限：照实说", "花费上限" in raises(lambda: shell.ask("hatch-sbx-main", ["true"])))
faults.clear()
real_talk, asked = P._talk, []


def short_line(box, argv, timeout, hear):
    """第一次只等 1 秒就断。"""
    asked.append(argv[1])
    return real_talk(box, argv, 1 if len(asked) == 1 else timeout, hear)


P._talk = short_line
r = P.exec("sandbox", "echo x >> once; for i in 1 2 3 4; do echo $i; sleep 0.5; done")
check("断线后命令照跑，接上去听完，一句不漏也不重", (r["stdout"], r["exit"], asked, (box["dir"] / "once").read_text()), ("1\n2\n3\n4\n", 0, ["go", "hear"], "x\n"))
P._talk = real_talk
stopped = {}
going = threading.Thread(target=lambda: stopped.update(P.exec("sandbox", "echo go; sleep 5; echo never > late2", run_id="r9")))
going.start()
time.sleep(1)
check("停：命令真的停下", (P.stop_command("sandbox", "r9"), going.join(), stopped["error"], stopped["stdout"], (box["dir"] / "late2").exists()),
      (True, None, provider.STOPPED, "go\n", False))

# ---- 3 睡与醒
check("运行中", P.state("sandbox"), "running")
check("睡下", (P.stop("sandbox"), P.state("sandbox"), P.is_up("sandbox")), (None, "sleeping", False))
calls.clear()
P.state("sandbox")
check("看状态不叫醒它", [c[2] for c in calls], [""])
check("睡着时来命令：自动醒，文件还在", (P.exec("sandbox", "cat keep || echo no; echo 1 > keep")["stdout"], P.stop("sandbox"), P.exec("sandbox", "cat keep")["stdout"]), ("no\n", None, "1\n"))

# 面板上的「正在休眠…」「唤醒中…」：从发出命令标到平台确认到位，成不成都要清掉
from agent.api import arch_status
from agent.compute import cells  # noqa: E402


class Row:
    """cell_activity 里 cloud 那一行的替身。"""
    transition, marks = None, []

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def fetchall(self): return [("cloud", "platform", self.transition, 0.5 if self.transition else None, 0.0, None, None)]

    def execute(self, q, args=()):
        if q.startswith("update") and "transition=null" in q:
            if args == ("cloud", self.transition):
                self.transition = None
        elif q.startswith("update"):
            self.transition = args[0]
        self.marks.append(self.transition) if q.startswith("update") else None
        return self


row, seen = Row(), []
real_connect, cells.db.connect = cells.db.connect, lambda *a, **k: row
real_stream = sprites_client.stream


def watched(method, path, *a, **k):
    """平台每报一步就看一眼面板会显示什么。"""
    for event in real_stream(method, path, *a, **k):
        if path.endswith("/exec"):   # 睡之前先等改动传完
            yield event
            continue
        seen.append((path.rsplit("/", 1)[1], event["type"], arch_status._cloud(arch_status._records(), "cloud")))
        yield event


sprites_client.stream = watched
providers._checked.clear()
check("让它睡：平台确认之前一直是正在休眠", (cells.sleep_cloud("cloud"), seen, arch_status._cloud(arch_status._records(), "cloud")),
      (None, [("suspend", "sprite_status", "going_to_sleep"), ("suspend", "sprite_stopped", "going_to_sleep")], "sleeping"))
seen.clear()
check("动手前叫醒：平台确认之前一直是唤醒中", (forks.awake("cloud"), seen, arch_status._cloud(arch_status._records(), "cloud")),
      (None, [("start", "sprite_resumed", "waking")], "running"))
seen.clear()
row.marks.clear()
check("本来就醒着：不再启动，也不标", (forks.awake("cloud"), seen, row.marks), (None, [], []))
P.stop("sandbox")
faults["start"] = (200, {"type": "sprite_status", "status": "resuming"})
check("平台没说醒好就断了：不放行，标记清掉", ("没有叫醒" in (forks.awake("cloud") or ""), row.transition, arch_status._cloud(arch_status._records(), "cloud")), (True, None, "sleeping"))
faults["start"] = (503, {"error": "down", "code": "control_plane_unavailable"})
check("叫不醒：不放行，标记清掉", ("没有执行" in (forks.awake("cloud") or ""), row.transition), (True, None))
faults.clear()
P.start("sandbox")
faults["suspend"] = (503, {"error": "down", "code": "control_plane_unavailable"})
check("睡不下：说原因，标记清掉", ("control_plane_unavailable" in (cells.sleep_cloud("cloud") or ""), row.transition, arch_status._cloud(arch_status._records(), "cloud")), (True, None, "running"))
faults.clear()
real_busy, arch_status._busy = arch_status._busy, lambda: "有任务正在进行，等它结束再休眠。"
row.marks.clear()
check("有任务时点休眠：拦下，从头到尾不标正在休眠", (arch_status.sleep_cloud("cloud", "t")[1], row.marks, box["status"]), (409, [], "running"))
arch_status._busy = real_busy
row.transition = "sleeping"
check("正在切换时再点：不重复发", arch_status.sleep_cloud("cloud", "t")[1], 409)
row.transition = None
sprites_client.stream = real_stream
cells.db.connect = lambda *a, **k: (_ for _ in ()).throw(OSError("db down"))
P.stop("sandbox")
check("标记写不上只影响显示，照样叫醒", (forks.awake("cloud"), P.state("sandbox")), (None, "running"))
cells.db.connect = real_connect

# ---- 4 机器是沙箱的家：不搬文件，不管它什么时候睡
calls.clear()
P.exec("sandbox", "echo v1 > a.txt")
check("一条命令：跑，再等改动传完；不搬文件", [c[2] for c in calls], ["exec", "exec"])
files_client.cloud.ago = 0.0
calls.clear()
P.exec("sandbox", "true")
check("页面刚改过文件：先让机器重新列目录", ["refresh" in str(c[3]) for c in calls], [True, False, False])
files_client.cloud.ago = 9999.0
check("睡眠用平台默认的，建机时不传", sorted(box["made"]["config"]), ["max_cpus", "max_ram_gb"])
P.stop("sandbox")
P._ready.clear()   # 换了一个后端副本
calls.clear()
check("睡过、换了副本：按名字取回同一台，文件还在，没有重建", (P.exec("sandbox", "cat a.txt")["stdout"], [c for c in calls if c[:2] == ("POST", "")]), ("v1\n", []))

# ---- 5 留底、恢复、复制
P.exec("sandbox", "printf '牛奶 鸡蛋 面包' > 清单")
v = P.checkpoint("sandbox", "第一版")
P.exec("sandbox", "printf '蛋糕 红酒' > 清单; touch extra")
check("留底列得出来", [(c["id"], c["name"]) for c in P.list_checkpoints("sandbox")], [(v["id"], "第一版")])
back = P.restore("sandbox", v["id"])
check("恢复：内容回来，后建的没了", (back["restored"], P.exec("sandbox", "cat 清单; ls extra 2>/dev/null")["stdout"]), (v["id"], "牛奶 鸡蛋 面包"))
P.stop("sandbox")
check("睡着时恢复：先叫醒再恢复", P.restore("sandbox", v["id"])["restored"], v["id"])
P._ready.clear()
runs, plain = [], shell.talk
def flaky(*a, **k):
    runs.append(a[1])
    if len(runs) == 1:
        raise sprites_client.SpritesError(503, "sprite_unavailable", "")
    return plain(*a, **k)
shell.talk = flaky
check("刚建好回 503：只重试准备那一句，用户的命令只跑一次", (P.exec("sandbox", "echo once")["stdout"], sum("echo once" in str(r) for r in runs)), ("once\n", 1))
shell.talk = plain
check("恢复不存在的编号：报错，不当成功", "no such checkpoint" in raises(lambda: P.restore("sandbox", "1798800099999-abcdef")))
h = P.fork("sandbox", P.fork_handle("fork-12345678"))
P.exec(h, "rm 清单")
check("复制的那台删了，原来那台还在", (P.exec(h, "ls 清单")["exit"] != 0, P.exec("sandbox", "cat 清单")["stdout"]), (True, "牛奶 鸡蛋 面包"))
check("复制的那台也有出网规则和花费上限", (boxes["hatch-sandbox-12345678"]["rules"], boxes["hatch-sandbox-12345678"]["cap"]), (vm.egress_rules(), 500))
check("刚复制出来是停着的，也算能用", "error" in P.probe(h), False)
P.destroy_fork(h)
check("删两次都算成功；没了就不会偷偷重建", (P.destroy(h), bool(raises(lambda: P.exec(h, "true"))), "hatch-sandbox-12345678" in boxes), (None, True, False))
data = os.urandom(400_000)
shell.write_as_user("hatch-sbx-main", "/@w/r.bin", data)
check("二进制文件逐字节写进去", (boxes["hatch-sbx-main"]["dir"] / "r.bin").read_bytes() == data)

# ---- 6 审批与路由：云端的动作在云端做，批文和沙箱的不通用
for action, body in (("vm_fork", {"name": "a", "checkpoint": "v1"}), ("sandbox_checkpoint_restore", {"checkpoint_id": "v1"}),
                     ("sandbox_exec", {"cmd": "ls"}), ("sandbox_skill_save", {"name": "a", "content": "b"})):
    text = vmops.content_of(action, body, "cloud")
    check(f"{action}：云端要重新批，卡上写云端", (text != vmops.content_of(action, body), card_rules.place_of(text)), (True, "cloud"))
    check(f"{action}：沙箱的原文没变", vmops.content_of(action, body), approval.action_content(action, body))
check("只有跑命令的卡写时限", [card_rules.timeout_of(vmops.content_of(*a, "cloud")) for a in (("sandbox_exec", {"cmd": "ls"}), ("vm_fork", {"name": "a"}))], [15, None])
computes.current = lambda: "cloud"
providers._checked.clear()   # 前面没填令牌时查的那次不算数了
check("留底、技能、复制定在云端", computes.pin_env(), {"env": "cloud"})
check("复制前的预查按云端的编号格式", (forks.precheck("1798800000000-abcdef", "cloud"), "格式不对" in forks.precheck("v3", "cloud")), (None, True))
computes._home_of = lambda env: "sandbox"
check("沙箱那边复制的，云端不能用", "切回 HatchOS VM" in computes.pin_env("fork-1"))
computes._home_of = lambda env: "cloud"
check("云端自己复制的能用", computes.pin_env("fork-1"), {"env": "fork-1"})
computes.current = lambda: "sandbox"
check("反过来，沙箱里不能用云端那台", "切回 Sprites" in computes.pin_env("fork-1"))
print("失败", BAD, flush=True)
os._exit(bool(BAD))
