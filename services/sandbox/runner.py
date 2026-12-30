"""命令怎么跑：一次性的，或在常驻 shell 会话里；每次执行都记进流水。"""
import os
import re
import select
import signal
import subprocess
import threading
import time
import uuid
from collections import deque

WORKSPACE = "/workspace"
OUTPUTS = os.path.join(WORKSPACE, ".outputs")
MAX_OUTPUT = 8000          # 回给调用方的输出上限（字符），超过就截断、全文落盘
SESSION_WAIT_S = 3         # 会话忙时最多等几秒；要小于 sentinel 多留的 5 秒
DEFAULT_TIMEOUT_S, MAX_TIMEOUT_S = 15, 120
STDERR_WAIT_S = 0.5        # 标准输出已经收口，标准错误的收口最多再等这么久（会话里可能把它关了）
TERMINAL_CHARS = 20000     # 每个会话留多少终端内容给设置页看

_sessions = {}
_sessions_lock = threading.Lock()
_journal = deque(maxlen=200)
_journal_lock = threading.Lock()


class Shell:
    """一个常驻 /bin/sh 进程：命令从 stdin 喂进去，用标记行收口。"""

    def __init__(self, sid):
        self.sid = sid
        self.proc = subprocess.Popen(
            ["/bin/sh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=WORKSPACE, bufsize=0)
        self.alive = True
        self.busy = threading.Lock()   # 一个 shell 同时只跑一条命令，否则输出会串
        self.created = time.time()
        self.last_used = time.time()
        self.cwd = WORKSPACE
        self.history = deque(maxlen=20)
        self.terminal = ""

    def note(self, cmd, result):
        self.last_used = time.time()
        self.terminal = (self.terminal + f"$ {cmd}\n{result.get('output', '')}\n")[-TERMINAL_CHARS:]
        self.history.append({"ts": time.time(), "cmd": cmd[:200],
                             "exit": result.get("exit")})

    def run(self, cmd, timeout):
        marker = f"__SBX_DONE_{uuid.uuid4().hex[:10]}__"
        script = f"{cmd}\necho {marker}:$?:$(pwd); echo {marker} >&2\n"
        try:
            self.proc.stdin.write(script.encode())
            self.proc.stdin.flush()
        except BrokenPipeError:
            self.alive = False
            return {**said(b"", b""), "error": "session shell died", "exit": None}
        heard, timed_out = self._read_until(marker.encode(), timeout)
        texts = heard.texts(marker.encode())
        if timed_out:
            self.kill()   # 会话作废，下次调用会重建
            return {**{k: v[-2000:] for k, v in texts.items()}, "timed_out": True, "exit": None,
                    "error": f"timeout after {timeout}s (session reset)"}
        done = re.search(re.escape(marker) + r":(\d+):(\S*)", heard.streams["stdout"].decode(errors="replace"))
        if done and done[2]:
            self.cwd = done[2]
        return {**texts, "timed_out": False, "exit": int(done[1]) if done else None}

    def kill(self):
        try:
            self.proc.kill()
        except Exception:
            pass   # 已经没了
        self.alive = False

    def _read_until(self, marker, timeout):
        """读到两路都收口为止，返回 (听到的, 超时了没有)。shell 自己退出也会停，并标成不可用。"""
        names = {self.proc.stdout.fileno(): "stdout", self.proc.stderr.fileno(): "stderr"}
        heard, deadline = Heard(), time.time() + timeout
        while True:
            closed = [name for name in names.values() if marker in heard.streams[name]]
            if len(closed) == 2:
                return heard, False
            if closed == ["stdout"]:   # 命令已经跑完，剩下的只是标准错误的尾巴
                deadline = min(deadline, time.time() + STDERR_WAIT_S)
            # 必须用 select 等可读：直接 read 会被无输出的命令（如 sleep）
            # 阻塞过截止时间，超时就形同虚设
            ready, _, _ = select.select(list(names), [], [], max(0, deadline - time.time()))
            if not ready:
                return heard, "stdout" not in closed
            for fd in ready:
                chunk = os.read(fd, 4096)
                if not chunk:
                    self.alive = False
                    return heard, False
                heard.add(names[fd], chunk)


class Heard:
    """一条命令说的话：两路各存一份，并记下谁先谁后，好拼出合在一起的那份。"""

    def __init__(self):
        self.streams = {"stdout": b"", "stderr": b""}
        self.order = []   # (哪一路, 从哪, 到哪)

    def add(self, name, chunk):
        start = len(self.streams[name])
        self.streams[name] += chunk
        self.order.append((name, start, start + len(chunk)))

    def texts(self, marker):
        """去掉收口标记之后的三份文字。"""
        end = {name: data.find(marker) if marker in data else len(data) for name, data in self.streams.items()}
        both = b"".join(self.streams[name][start:min(stop, end[name])] for name, start, stop in self.order)
        return {"output": both.decode(errors="replace"),
                **{name: data[:end[name]].decode(errors="replace") for name, data in self.streams.items()}}


def said(stdout, stderr):
    return {"output": (stdout + stderr).decode(errors="replace"), "stdout": stdout.decode(errors="replace"),
            "stderr": stderr.decode(errors="replace"), "timed_out": False}


def run_command(cmd, session=None, timeout=DEFAULT_TIMEOUT_S, label=None):
    """跑一条命令并记流水。给了 session 就在那个常驻 shell 里跑，否则起一个一次性的。"""
    timeout = max(1, min(int(timeout), MAX_TIMEOUT_S))
    started = time.time()
    result = _run_in_session(cmd, session, timeout) if session else _run_once(cmd, timeout)
    result = {**result, "ms": int((time.time() - started) * 1000)}
    output = result.get("output", "")
    with _journal_lock:
        _journal.appendleft({"ts": time.time(), "label": (label or cmd)[:300], "session": session,
                             "exit": result.get("exit"), "ms": result["ms"],
                             "out_len": len(output), "preview": output[:400]})
    return result


def _run_once(cmd, timeout):
    try:
        done = subprocess.run(["/bin/sh", "-c", cmd], cwd=WORKSPACE,
                              capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as late:
        return {**said(late.stdout or b"", late.stderr or b""), "timed_out": True,
                "error": f"timeout after {timeout}s", "exit": None}
    return {**said(done.stdout, done.stderr), "exit": done.returncode}


def _run_in_session(cmd, session, timeout):
    deadline = time.time() + SESSION_WAIT_S
    while True:
        shell = _get_session(session)
        if not shell.busy.acquire(timeout=max(0, deadline - time.time())):
            return {**said(b"", b""), "exit": None,
                    "error": f"session {session} is busy with another command; "
                             "this command was NOT run (use another session or retry later)"}
        try:
            if not shell.alive:   # 等锁期间上一条超时，shell 已作废：换新的
                continue
            result = shell.run(cmd, timeout)
            shell.note(cmd, result)
            return result
        finally:
            shell.busy.release()


def _get_session(sid):
    with _sessions_lock:
        shell = _sessions.get(sid)
        if shell is None or not shell.alive:
            shell = _sessions[sid] = Shell(sid)
        return shell


def clip(result):
    """输出太长就只回头尾，全文存进工作区。truncated 写明截没截。"""
    output = result.get("output", "")
    if len(output) <= MAX_OUTPUT:
        return {**result, "truncated": False}
    os.makedirs(OUTPUTS, exist_ok=True)
    path = os.path.join(OUTPUTS, f"{int(time.time())}.log")
    with open(path, "w", encoding="utf-8") as f:
        f.write(output)

    def ends(text):
        return text if len(text) <= MAX_OUTPUT // 2 else (
            text[:3000] + f"\n...[输出过长，全文存 {path}]...\n" + text[-1000:])
    return {**result, "truncated": True, **{k: ends(result.get(k, "")) for k in ("output", "stdout", "stderr")}}


def stop_all_processes():
    """停掉沙箱里除守护进程以外的一切。只杀会话的 shell 不够：
    它们起的后台进程会继续往正在恢复的目录里写。守护进程是容器的
    1 号进程，kill(-1) 恰好覆盖其余所有进程。"""
    if os.getpid() == 1:
        try:
            os.kill(-1, signal.SIGKILL)
        except ProcessLookupError:
            pass   # 本来就没有别的进程
    for shell in list(_sessions.values()):
        shell.alive = False
        shell.proc.kill()


def forget_sessions():
    """等所有会话进程真正退出，再清空登记。"""
    with _sessions_lock:
        for shell in _sessions.values():
            shell.proc.wait()
        _sessions.clear()


# ---------- 给设置页看的现状 ----------

def alive_sessions():
    return [sid for sid, shell in list(_sessions.items()) if shell.alive]


def describe_sessions():
    return [{"sid": sid, "alive": shell.alive, "created": shell.created,
             "last_used": shell.last_used, "cwd": shell.cwd,
             "history": list(shell.history), "terminal": shell.terminal[-4000:]}
            for sid, shell in list(_sessions.items())]


def recent_journal(limit):
    with _journal_lock:
        return list(_journal)[:limit]


def list_processes():
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\x00", b" ").decode(errors="replace").strip()
            with open(f"/proc/{name}/stat") as f:
                state = f.read().rsplit(")", 1)[-1].split()[0]
        except Exception:
            continue   # 列目录之后它就退出了
        if cmd:
            found.append({"pid": int(name), "cmd": cmd, "state": state})
    return sorted(found, key=lambda p: p["pid"])
