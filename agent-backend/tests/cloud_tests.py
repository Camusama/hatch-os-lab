#!/usr/bin/env python3
"""云端（Sprites）的离线测试：假的云端接口按官方 OpenAPI（2026-12-01）的事件格式应答，命令在临时文件夹里真跑。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/cloud_tests.py
测不到的：真机器的睡醒、出网规则真的拦不拦。那些在真账号上用 tools/vm_provider_drill.py 验。"""
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))
TMP = pathlib.Path(tempfile.mkdtemp()).resolve()
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://secret@127.0.0.1:9/x", SPRITES_TOKEN="")
from agent import computes, forks, home_client, shared_files, sprites_client, vm_sprites, vmops, vmprovider  # noqa: E402
from agent.policy import approval, card_rules  # noqa: E402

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
(TMP / "bin" / "chown").write_text("#!/bin/sh\nexit 0\n")
(TMP / "bin" / "chown").chmod(0o755)
vm_sprites.WORKDIR, vm_sprites.SHARED = "/@w", "/@w/shared"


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
        real = lambda text: text.replace("/@w", str(box["dir"]))  # noqa: E731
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
            try:
                p = subprocess.run([sys.executable if a == "python3" else real(a) for a in body["argv"]], cwd=real(body["dir"]), capture_output=True,
                                   text=True, timeout=body["timeout_ms"] / 1000, env={"PATH": f"{TMP}/bin:/usr/bin:/bin", "HOME": str(box["dir"])})
            except subprocess.TimeoutExpired as exc:
                return self.reply(200, {"type": "exec_status"}, {"type": "stdout", "data": (exc.stdout or b"").decode()},
                                  {"type": "error", "error": {"code": "exec_timeout", "message": "killed", "details": {}, "request_id": None}})
            return self.reply(200, {"type": "exec_status"}, {"type": "stdout", "data": p.stdout}, {"type": "stderr", "data": p.stderr},
                              {"type": "exec", "exit_status": p.returncode, "stdout": p.stdout, "stderr": p.stderr})
        if op == "stop":
            box["status"] = "warm"
            return self.reply(200, {"type": "sprite_status"}, {"type": "sprite_stopped", "status": "warm_stopped"})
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

# ---- 假家目录：写入先排队，flush() 才落盘，和真的文件服务一样
home, staged = {}, []


def home_request(path_qs, body=None, timeout=15):
    url = urllib.parse.urlparse(path_qs)
    path = urllib.parse.parse_qs(url.query).get("path", [""])[0]
    if url.path == "/staged":
        return json.dumps({"staged": [{"path": r["path"], "status": r["status"]} for r in staged]})
    if url.path == "/write":
        staged.append({**body, "status": "pending"})
        return json.dumps({"staged_id": "1"})
    if url.path == "/read":
        return home[path].decode("utf-8", "replace")
    names = {k[len(path) + 1:].split("/")[0] + ("/" if "/" in k[len(path) + 1:] else "") for k in home if k.startswith(path + "/")}
    if not names:
        raise shared_files.urllib.error.HTTPError(path_qs, 404, "no", None, None)
    return json.dumps({"entries": sorted(names)})


def flush():
    for r in staged:
        if r["status"] == "pending":
            now, want = home.get(r["path"]), r.get("expected_sha256")
            r["status"] = "conflict" if want and (now is None or shared_files.sha(now) != want) else "applied"
            if r["status"] == "applied":
                home[r["path"]] = r["content"].encode()


home_client.request = home_request

# ---- 1 没配好
P = vm_sprites.SpritesProvider()
vmprovider._sprites = P
check("没填令牌：未配置", P.missing(), "未配置：还没有填云端的访问令牌")
check("没填令牌：执行层不跑，也不落到别的端", "未配置" in vmops.execute("cloud", "ls", None)["error"])
os.environ["SPRITES_TOKEN"] = "wrong-secret"
check("令牌不对：照实说，不露令牌", P.missing(), "未配置：云端不认这个访问令牌")
real_api, sprites_client.API = sprites_client.API, "http://127.0.0.1:9/v1"
check("连不上不说成未配置", P.missing(), "云端没有响应")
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
check("最后一条规则是全拒", box["rules"][-1], {"domain": "*", "action": "deny"})
gate = re.search(r'"EGRESS_ALLOW",\s*((?:"[^"]*"\s*)+)\)', (ROOT / "services/egressgate/app.py").read_text())
check("白名单和本机出口门同一份", "".join(re.findall(r'"([^"]*)"', gate[1])), vm_sprites.EGRESS_ALLOW)
box["rules"] = []
P._ready.clear()
P.exec("sandbox", "true")
check("规则被人撤了：跑命令前补回去", box["rules"], vm_sprites.egress_rules())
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
r = P._run("hatch-sbx-main", ["true"], 5)
check("断线：说结果不明，不重跑", (r["exit"], "没有重跑" in r["error"], len(calls)), (None, True, 1))
faults["exec"] = (403, {"error": {"code": "sprite_spend_limit_reached", "message": "x", "details": {}, "request_id": None}})
check("到花费上限：照实说", "花费上限" in raises(lambda: P._run("hatch-sbx-main", ["true"], 5)))
faults.clear()

# ---- 3 睡与醒
check("运行中", P.state("sandbox"), "running")
check("睡下", (P.stop("sandbox"), P.state("sandbox"), P.is_up("sandbox")), (None, "sleeping", False))
calls.clear()
P.state("sandbox")
check("看状态不叫醒它", [c[2] for c in calls], [""])
check("睡着时来命令：自动醒，文件还在", (P.exec("sandbox", "cat keep || echo no; echo 1 > keep")["stdout"], P.stop("sandbox"), P.exec("sandbox", "cat keep")["stdout"]), ("no\n", None, "1\n"))

# ---- 4 共享文件夹
P.exec("sandbox", "echo v1 > shared/a.txt; mkdir -p shared/d; echo x > shared/d/b.txt; echo private > c.txt")
check("命令改过的交回家目录的 workspace/，别的不交", sorted(r["path"] for r in staged), ["workspace/a.txt", "workspace/d/b.txt"])
n = len(staged)
P.exec("sandbox", "true")
check("还在排队的不重复交太多、也不被旧内容盖掉", (box["dir"] / "shared/a.txt").read_text(), "v1\n")
flush()
n = len(staged)
P.exec("sandbox", "true")
check("落盘之后没变就不再交", len(staged), n)
home["workspace/a.txt"] = b"from home\n"
check("家目录改了：下一条命令就看得到", P.exec("sandbox", "cat shared/a.txt")["stdout"], "from home\n")
check("被盖掉的那份留着", (box["dir"] / "shared-old/a.txt").read_text(), "v1\n")
P.exec("sandbox", "echo cloud > shared/a.txt")
home["workspace/a.txt"] = b"home again\n"
flush()
check("两边都改了：记冲突，不覆盖家目录", (staged[-1]["status"], home["workspace/a.txt"]), ("conflict", b"home again\n"))
home["memory/secret.md"] = b"private"
P.exec("sandbox", "true")
check("家目录别的文件夹不出去", "secret" in "".join(p.name for p in box["dir"].rglob("*")), False)
r = P.exec("sandbox", "ln -s /etc/passwd shared/link; head -c 300000 /dev/zero > shared/big.bin")
check("链接不跟；太大的不交并说明", ("big.bin" in r["note"], any("link" in s["path"] or "big" in s["path"] for s in staged)), (True, False))
check("不认往外跑的路径", [shared_files.safe(p) for p in ("../x", "/etc/x", "a/../b", "a\\b", ".git/x", "a/b.txt")], [False] * 5 + [True])
flush()
home_client.request = lambda *_a, **_k: (_ for _ in ()).throw(OSError("文件服务没开"))
r = P.exec("sandbox", "echo ok")
check("文件服务不在：命令照跑，说明没同步", (r["stdout"], "没有同步" in r["note"]), ("ok\n", True))
check("文件服务不在：不睡，免得丢改动", "先不睡" in (P.stop("sandbox") or ""))
home_client.request = home_request
(box["dir"] / "shared/big.bin").unlink()

# ---- 5 留底、恢复、复制
P.exec("sandbox", "printf '牛奶 鸡蛋 面包' > 清单")
v = P.checkpoint("sandbox", "第一版")
P.exec("sandbox", "printf '蛋糕 红酒' > 清单; touch extra")
check("留底列得出来", [(c["id"], c["name"]) for c in P.list_checkpoints("sandbox")], [(v["id"], "第一版")])
back = P.restore("sandbox", v["id"])
check("恢复：内容回来，后建的没了", (back["restored"], P.exec("sandbox", "cat 清单; ls extra 2>/dev/null")["stdout"]), (v["id"], "牛奶 鸡蛋 面包"))
check("恢复不存在的编号：报错，不当成功", "checkpoint_not_found" in raises(lambda: P.restore("sandbox", "v99")))
h = P.fork("sandbox", P.fork_handle("fork-12345678"))
P.exec(h, "rm 清单")
check("复制的那台删了，原来那台还在", (P.exec(h, "ls 清单")["exit"] != 0, P.exec("sandbox", "cat 清单")["stdout"]), (True, "牛奶 鸡蛋 面包"))
check("复制的那台也有出网规则和花费上限", (boxes["hatch-sandbox-12345678"]["rules"], boxes["hatch-sandbox-12345678"]["cap"]), (vm_sprites.egress_rules(), 500))
n = len(staged)
P.exec(h, "echo t > shared/from-fork.txt")
check("复制的那台不往家目录交", len(staged), n)
check("刚复制出来是停着的，也算能用", "error" in P.probe(h), False)
P.destroy_fork(h)
check("删两次都算成功；没了就不会偷偷重建", (P.destroy(h), bool(raises(lambda: P.exec(h, "true"))), "hatch-sandbox-12345678" in boxes), (None, True, False))
data = os.urandom(400_000)
P.write_file("sandbox", "/@w/r.bin", data)
check("二进制文件逐字节进出", P.read_file("sandbox", "/@w/r.bin") == data)

# ---- 6 审批与路由：云端的动作在云端做，批文和沙箱的不通用
for action, body in (("vm_fork", {"name": "a", "checkpoint": "v1"}), ("sandbox_checkpoint_restore", {"checkpoint_id": "v1"}),
                     ("sandbox_exec", {"cmd": "ls"}), ("sandbox_skill_save", {"name": "a", "content": "b"})):
    text = vmops.content_of(action, body, "cloud")
    check(f"{action}：云端要重新批，卡上写云端", (text != vmops.content_of(action, body), card_rules.place_of(text)), (True, "cloud"))
    check(f"{action}：沙箱的原文没变", vmops.content_of(action, body), approval.action_content(action, body))
check("只有跑命令的卡写时限", [card_rules.timeout_of(vmops.content_of(*a, "cloud")) for a in (("sandbox_exec", {"cmd": "ls"}), ("vm_fork", {"name": "a"}))], [15, None])
computes.current = lambda: "cloud"
vmprovider._cloud_checked = (0.0, "")   # 前面没填令牌时查的那次不算数了
check("留底、技能、复制定在云端", computes.pin_machine(), {"env": "cloud"})
check("复制前的预查按云端的编号格式", (forks.precheck("v3", "cloud"), "格式不对" in forks.precheck("20261228-101010-abcdef", "cloud")), (None, True))
computes._home_of = lambda env: "sandbox"
check("沙箱那边复制的，云端不能用", "切回沙箱" in computes.pin_env("fork-1"))
computes._home_of = lambda env: "cloud"
check("云端自己复制的能用", computes.pin_env("fork-1"), {"env": "fork-1"})
computes.current = lambda: "sandbox"
check("反过来，沙箱里不能用云端那台", "切回云端" in computes.pin_env("fork-1"))
computes.current = lambda: "host"
check("本地电脑没有这些功能", "没有这个功能" in computes.pin_machine())
print("失败", BAD, flush=True)
os._exit(bool(BAD))
