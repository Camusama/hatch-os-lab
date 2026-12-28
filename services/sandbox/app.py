#!/usr/bin/env python3
"""Sandbox cell：给主 agent 干活的隔离执行面（对照 E2B 的 envd + microVM）。

原图与业界做法（E2B / OpenAI Sandbox Agents）的共同形状：
- harness（编排、审批、审计）在沙箱外，compute（跑命令、改文件）在沙箱内
- 沙箱里有个守护进程（E2B 叫 envd），命令、文件、技能都经它
- 会话是持久的 shell 进程：cwd、环境变量、起的进程都跨调用活着
- 技能（skill）是存在持久存储里的脚本，拿出来就能在沙箱里跑
- 每次执行都被外面的 sentinel 审计（请求只能从 sentinel 进来）

教学简化，如实标注：隔离用容器（独立网络、只读根、cap 全丢、限内存/CPU），
不是 Firecracker microVM；没有模板快照与 pause/resume，持久性靠卷，
回到某个时间点靠 /checkpoints（tar 快照，见 checkpoints.py）。
本服务只在 sandboxzone 网络里：谁想执行命令，都要先过 sentinel 的
scope 与审计（见 sentinel 的 /call 转发）。fork 出来的沙箱也在这张网上，
所以守护进程只认 sentinel 来的连接，别的沙箱直连一律拒绝。
"""
import json
import os
from collections import deque
import re
import select
import signal
import socket
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import checkpoints

WORKSPACE = "/workspace"
SKILLS_DIR = "/skills"
OUTPUTS = os.path.join(WORKSPACE, ".outputs")
MAX_OUT = 8000
NAME_OK = re.compile(r"^[A-Za-z0-9_.-]+$")

_sessions = {}
_lock = threading.Lock()
_journal = deque(maxlen=200)
_jlock = threading.Lock()
CHECKPOINTS = checkpoints.Store(
    "/checkpoints", "sbx", "sandbox",
    {"workspace": WORKSPACE, "skills": SKILLS_DIR})


class Activity:
    """会改动环境的请求都在这里登记；恢复检查点时先关门、再清场。"""

    def __init__(self):
        self.cond = threading.Condition()
        self.active = 0
        self.closed = False

    def enter(self):
        with self.cond:
            if self.closed:
                return False
            self.active += 1
            return True

    def leave(self):
        with self.cond:
            self.active -= 1
            self.cond.notify_all()

    def close_and_drain(self, stop):
        """关门，反复调用 stop() 直到在途请求全部退出。"""
        with self.cond:
            if self.closed:
                raise RuntimeError("another restore is in progress")
            self.closed = True
            while True:
                stop()
                if self.active == 0:
                    return
                self.cond.wait(0.2)

    def reopen(self):
        with self.cond:
            self.closed = False


ACTIVITY = Activity()


def from_sentinel(ip):
    """只放行 sentinel 与本容器回环。cap 全丢，同网的沙箱伪造不了源地址。
    每次现解析：sentinel 重建后会换 IP。解析不出来就拒绝。"""
    if ip == "127.0.0.1":
        return True
    for _ in range(3):   # Colima 的容器 DNS 会间歇性失败，重试即好
        try:
            return ip in socket.gethostbyname_ex("sentinel")[2]
        except OSError:
            time.sleep(0.3)
    return False


def stop_all_processes():
    """停掉沙箱里除守护进程以外的一切。只杀会话的 shell 不够：
    它们起的后台进程会继续往正在恢复的目录里写。守护进程是容器的
    1 号进程，kill(-1) 恰好覆盖其余所有进程。"""
    if os.getpid() == 1:
        try:
            os.kill(-1, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for s in list(_sessions.values()):
        s.alive = False
        s.proc.kill()


def restore_checkpoint(cid):
    CHECKPOINTS.verify(cid)   # 编号不对或归档损坏时，不白白打断正在跑的活
    ACTIVITY.close_and_drain(stop_all_processes)
    try:
        with _lock:
            for s in _sessions.values():
                s.proc.wait()
            _sessions.clear()
        return CHECKPOINTS.restore(cid)
    finally:
        ACTIVITY.reopen()


def jlog(entry):
    with _jlock:
        _journal.appendleft(entry)


class Shell:
    """一个常驻 /bin/sh 进程：命令从 stdin 喂进去，用标记行收口。"""

    def __init__(self, sid):
        self.sid = sid
        self.proc = subprocess.Popen(
            ["/bin/sh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, cwd=WORKSPACE, bufsize=0)
        self.alive = True
        self.busy = threading.Lock()   # 一个 shell 同时只跑一条命令，否则输出会串
        self.created = time.time()
        self.last_used = time.time()
        self.cwd = WORKSPACE
        self.history = deque(maxlen=20)
        self.buffer = ""

    def note(self, cmd, result):
        self.last_used = time.time()
        out = result.get("output", "")
        self.buffer = (self.buffer + f"$ {cmd}\n{out}\n")[-20000:]
        self.history.append({"ts": time.time(), "cmd": cmd[:200],
                             "exit": result.get("exit")})

    def run(self, cmd, timeout):
        token = uuid.uuid4().hex[:10]
        marker = f"__SBX_DONE_{token}__"
        script = f"{cmd}\necho {marker}:$?:$(pwd)\n"
        try:
            self.proc.stdin.write(script.encode())
            self.proc.stdin.flush()
        except BrokenPipeError:
            self.alive = False
            return {"error": "session shell died", "exit": None, "output": ""}
        deadline = time.time() + timeout
        buf = b""
        fd = self.proc.stdout.fileno()
        timed_out = False
        while time.time() < deadline:
            # 必须用 select 等可读：直接 read 会被无输出的命令（如 sleep）
            # 阻塞过截止时间，超时就形同虚设
            ready, _, _ = select.select([fd], [], [], deadline - time.time())
            if not ready:
                timed_out = True
                break
            chunk = os.read(fd, 4096)
            if not chunk:
                self.alive = False
                break
            buf += chunk
            if marker.encode() in buf:
                break
        else:
            timed_out = True
        if timed_out:
            # 超时：杀掉这个 shell，会话作废（下次调用会重建）
            try:
                self.proc.kill()
            except Exception:
                pass
            self.alive = False
            return {"error": f"timeout after {timeout}s (session reset)",
                    "exit": None, "output": buf.decode(errors="replace")[-2000:]}
        text = buf.decode(errors="replace")
        m = re.search(re.escape(marker) + r":(\d+):(\S*)", text)
        exit_code = int(m.group(1)) if m else None
        if m and m.group(2):
            self.cwd = m.group(2)
        output = text.split(marker)[0]
        return {"exit": exit_code, "output": output}


def get_session(sid):
    with _lock:
        s = _sessions.get(sid)
        if s is None or not s.alive:
            s = Shell(sid)
            _sessions[sid] = s
        return s


SESSION_WAIT = 3   # 会话忙时最多等几秒；要小于 sentinel 多留的 5 秒


def run_in_session(cmd, session, timeout):
    deadline = time.time() + SESSION_WAIT
    while True:
        sh = get_session(session)
        if not sh.busy.acquire(timeout=max(0, deadline - time.time())):
            return {"error": f"session {session} is busy with another command; "
                             "this command was NOT run (use another session or retry later)",
                    "exit": None, "output": ""}
        try:
            if not sh.alive:   # 等锁期间上一条超时，shell 已作废：换新的
                continue
            r = sh.run(cmd, timeout)
            sh.note(cmd, r)
            return r
        finally:
            sh.busy.release()


def run_command(cmd, session=None, timeout=15, label=None):
    timeout = max(1, min(int(timeout), 60))
    t0 = time.time()
    if session:
        r = run_in_session(cmd, session, timeout)
    else:
        try:
            pr = subprocess.run(["/bin/sh", "-c", cmd], cwd=WORKSPACE,
                                capture_output=True, timeout=timeout)
            r = {"exit": pr.returncode,
                 "output": (pr.stdout + pr.stderr).decode(errors="replace")}
        except subprocess.TimeoutExpired:
            r = {"error": f"timeout after {timeout}s", "exit": None, "output": ""}
    r = dict(r)
    r["ms"] = int((time.time() - t0) * 1000)
    jlog({"ts": time.time(), "label": (label or cmd)[:300], "session": session,
          "exit": r.get("exit"), "ms": r["ms"],
          "out_len": len(r.get("output", "")),
          "preview": r.get("output", "")[:400]})
    return r


def clip(result):
    out = result.get("output", "")
    if len(out) > MAX_OUT:
        os.makedirs(OUTPUTS, exist_ok=True)
        path = os.path.join(OUTPUTS, f"{int(time.time())}.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write(out)
        result = dict(result)
        result["output"] = (out[:3000] + f"\n...[输出过长，全文存 {path}]...\n" + out[-1000:])
    return result


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def parse_request(self):
        # 所有方法的公共入口，路由之前先验来源
        if not super().parse_request():
            return False
        if from_sentinel(self.client_address[0]):
            return True
        self._json(403, {"error": "only sentinel may call this sandbox"})
        return False

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def _checkpoints(self, method, body=None):
        self._json(*checkpoints.handle(CHECKPOINTS, method, self.path,
                                       body or {}, restore=restore_checkpoint))

    def do_DELETE(self):
        self._checkpoints("DELETE")

    def do_GET(self):
        if self.path == "/checkpoints":
            self._checkpoints("GET")
        elif self.path == "/health":
            self._json(200, {"service": "sandbox", "ok": True,
                             "sessions": [s for s, sh in list(_sessions.items()) if sh.alive]})
        elif self.path == "/skills":
            items = []
            if os.path.isdir(SKILLS_DIR):
                for name in sorted(os.listdir(SKILLS_DIR)):
                    p = os.path.join(SKILLS_DIR, name)
                    if os.path.isfile(p):
                        items.append({"name": name, "bytes": os.path.getsize(p)})
            self._json(200, {"skills": items})
        elif self.path == "/journal" or self.path.startswith("/journal?"):
            lim = 50
            if "limit=" in self.path:
                try:
                    lim = max(1, min(int(self.path.split("limit=")[1].split("&")[0]), 200))
                except Exception:
                    pass
            with _jlock:
                entries = list(_journal)[:lim]
            self._json(200, {"entries": entries})
        elif self.path == "/sessions":
            out = []
            for sid, sh in list(_sessions.items()):
                out.append({"sid": sid, "alive": sh.alive, "created": sh.created,
                            "last_used": sh.last_used, "cwd": sh.cwd,
                            "history": list(sh.history),
                            "terminal": sh.buffer[-4000:]})
            self._json(200, {"sessions": out})
        elif self.path == "/processes":
            procs = []
            for name in os.listdir("/proc"):
                if not name.isdigit():
                    continue
                try:
                    with open(f"/proc/{name}/cmdline", "rb") as f:
                        cmd = f.read().replace(b"\x00", b" ").decode(errors="replace").strip()
                    with open(f"/proc/{name}/stat") as f:
                        state = f.read().rsplit(")", 1)[-1].split()[0]
                    if cmd:
                        procs.append({"pid": int(name), "cmd": cmd, "state": state})
                except Exception:
                    pass
            procs.sort(key=lambda x: x["pid"])
            self._json(200, {"processes": procs})
        elif self.path.startswith("/files"):
            rel = self.path.split("path=", 1)[-1] if "path=" in self.path else ""
            target = os.path.normpath(os.path.join(WORKSPACE, rel))
            if not target.startswith(WORKSPACE) or not os.path.isdir(target):
                self._json(400, {"error": "bad path"})
                return
            self._json(200, {"path": rel or "/",
                             "entries": sorted(os.listdir(target))})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        data = self._body()
        if self.path.startswith("/checkpoints"):
            self._checkpoints("POST", data)
            return
        if not ACTIVITY.enter():
            self._json(409, {"error": "sandbox is being restored, retry shortly"})
            return
        try:
            self._work(data)
        finally:
            ACTIVITY.leave()

    def _work(self, data):
        if self.path == "/exec":
            r = run_command(data.get("cmd", ""), data.get("session"),
                            data.get("timeout", 15))
            self._json(200, clip(r))
        elif self.path == "/skills":
            name = data.get("name", "")
            if not NAME_OK.match(name) or name.startswith("."):
                self._json(400, {"error": "bad skill name"})
                return
            os.makedirs(SKILLS_DIR, exist_ok=True)
            with open(os.path.join(SKILLS_DIR, name), "w", encoding="utf-8") as f:
                f.write(data.get("content", ""))
            self._json(200, {"saved": name})
        elif self.path == "/skills/run":
            name = data.get("name", "")
            if not NAME_OK.match(name):
                self._json(400, {"error": "bad skill name"})
                return
            path = os.path.join(SKILLS_DIR, name)
            if not os.path.isfile(path) and os.path.isfile(path + ".py"):
                # 调用方（前端斜杠技能、主 agent 工具）用的是不带后缀的名字
                path += ".py"
                name += ".py"
            if not os.path.isfile(path):
                self._json(404, {"error": f"no such skill: {name}"})
                return
            args = data.get("args", "")
            if name.endswith(".py"):
                cmd = f"python3 -P {path} {args}"  # -P: 脚本目录不进 sys.path，防 uuid.py 这类与标准库同名的技能自撞
            else:
                cmd = f"sh {path} {args}"
            r = run_command(cmd, data.get("session"), data.get("timeout", 15),
                            label=f"skill:{name} {args}".strip())
            self._json(200, clip(r))
        else:
            self._json(404, {"error": "not found"})


if __name__ == "__main__":
    os.makedirs(WORKSPACE, exist_ok=True)
    os.makedirs(SKILLS_DIR, exist_ok=True)
    print("sandbox up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8009), H).serve_forever()
