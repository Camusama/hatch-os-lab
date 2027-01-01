"""命令怎么跑：一次性的，或在常驻 shell 会话里；每次执行都记进流水。"""
import codecs
import os
import re
import select
import subprocess
import threading
import time
import uuid
from collections import deque

import processes

WORKSPACE = "/workspace"
os.environ["PWD"] = WORKSPACE   # 它是个链接；告诉 shell 从这个名字进来的，不然显示成 /root/workspace
OUTPUTS = os.path.join(WORKSPACE, ".outputs")
MAX_OUTPUT = 8000          # 回给调用方的输出上限（字符），超过就截断、全文落盘
SESSION_WAIT_S = 3         # 会话忙时最多等几秒；要小于 sentinel 多留的 5 秒
DEFAULT_TIMEOUT_S, MAX_TIMEOUT_S = 15, 120
STDERR_WAIT_S = 0.5        # 命令已经结束，剩下的输出最多再等这么久（会话里可能把标准错误关了）
TICK_S = 0.1
LIVE_MAX = 64 * 1024       # 边跑边看的，最多留开头这么多字节
STOPPED = "用户点了停止，命令已经停下"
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
            stderr=subprocess.PIPE, cwd=WORKSPACE, bufsize=0, start_new_session=True)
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

    def run(self, cmd, timeout, heard):
        heard.marker = marker = f"__SBX_DONE_{uuid.uuid4().hex[:10]}__".encode()
        earlier = processes.group(self.proc.pid)   # 以前留在后台的，不归这条命令
        script = f"{cmd}\necho {marker.decode()}:$?:$(pwd); echo {marker.decode()} >&2\n"
        try:
            self.proc.stdin.write(script.encode())
            self.proc.stdin.flush()
        except BrokenPipeError:
            self.alive = False
            return {**said(b"", b""), "error": "session shell died", "exit": None}
        why = _listen(self.proc, heard, timeout)
        if why in ("timeout", "stopped"):   # 会话作废，下次调用会重建
            self.alive = False
            processes.stop(self.proc, earlier - {self.proc.pid})
            return heard.unfinished(why, f"timeout after {timeout}s (session reset)")
        self.alive = why != "died"
        done = re.search(re.escape(marker) + rb":(\d+):(\S*)", heard.streams["stdout"])
        if done and done[2]:
            self.cwd = done[2].decode(errors="replace")
        return {**heard.texts(), "timed_out": False, "exit": int(done[1]) if done else None}


def _listen(proc, heard, timeout):
    """听到命令结束为止，返回怎么结束的：done、timeout、stopped、died（会话的 shell 自己退出了）。
    会话里，听到收口标记算结束；一次性的，程序退出算结束。标准错误（或后台程序占着的输出）最多再等 STDERR_WAIT_S。"""
    names = {proc.stdout.fileno(): "stdout", proc.stderr.fileno(): "stderr"}
    deadline, tail = time.time() + timeout, None
    while True:
        open_ = {name for name in names.values() if not heard.closed(name)}
        if heard.marker and "stdout" not in names.values() and not heard.closed("stdout"):
            return "died"
        if heard.closed("stdout") if heard.marker else proc.poll() is not None:
            tail = tail or time.time() + STDERR_WAIT_S
            if not open_ or time.time() > tail:
                return "done"
        elif heard.stopping.is_set() or time.time() > deadline:
            return "stopped" if heard.stopping.is_set() else "timeout"
        # 每次最多等一小会儿：没有输出的命令（如 sleep）也要赶得上时限和停止
        for fd in select.select(list(names), [], [], TICK_S if names else 0)[0]:
            chunk = os.read(fd, 65536)
            if chunk:
                heard.add(names[fd], chunk)
            else:
                del names[fd]
        if not names:
            time.sleep(TICK_S / 5)


class Heard:
    """一条命令说的话：两路各存一份，并记下谁先谁后，好拼出合在一起的那份。边跑边有人来听（more）。"""

    def __init__(self):
        self.streams = {"stdout": bytearray(), "stderr": bytearray()}
        self.ends = {}   # 哪一路的收口标记到了，在第几个字节
        self.order = []   # (哪一路, 从哪, 到哪)
        self.live = b""   # 合在一起的开头 LIVE_MAX 字节，给边跑边看的人
        self.marker = b""   # 会话里的收口标记，一次性的没有
        self.stopping = threading.Event()   # 有人要停它

    def add(self, name, chunk):
        start = len(self.streams[name])
        self.streams[name] += chunk
        self.order.append((name, start, start + len(chunk)))
        if self.marker and name not in self.ends:
            at = self.streams[name].find(self.marker, max(0, start - len(self.marker)))
            if at >= 0:
                self.ends[name] = at
        self.live += chunk[:LIVE_MAX - len(self.live)]

    def closed(self, name):
        """会话里：这一路的收口标记整行都到了。"""
        return name in self.ends and b"\n" in self.streams[name][self.ends[name]:]

    def _end(self, data):
        """说的话到哪为止：收口标记不算，只来了一半的标记也先不算。"""
        if not self.marker:
            return len(data)
        whole = data.find(self.marker)
        if whole >= 0:
            return whole
        return len(data) - next((n for n in range(len(self.marker) - 1, 0, -1) if data.endswith(self.marker[:n])), 0)

    def more(self, at):
        """从第 at 个字节起新说的 → (文字, 下次从哪听)。"""
        new = self.live[at:self._end(self.live)]
        reader = codecs.getincrementaldecoder("utf-8")("replace")
        text = reader.decode(new)
        return text, at + len(new) - len(reader.getstate()[0])   # 半个字留到下次

    def texts(self):
        """去掉收口标记之后的三份文字。"""
        end = {name: self._end(data) for name, data in self.streams.items()}
        both = b"".join(self.streams[name][start:min(stop, end[name])] for name, start, stop in self.order)
        return {"output": both.decode(errors="replace"),
                **{name: data[:end[name]].decode(errors="replace") for name, data in self.streams.items()}}

    def unfinished(self, why, late):
        """到时限或被停的结果：已经说的都带上（最后 2000 字）。"""
        return {**{k: v[-2000:] for k, v in self.texts().items()}, "exit": None, "timed_out": why == "timeout",
                "error": late if why == "timeout" else STOPPED}


def said(stdout, stderr):
    return {"output": (stdout + stderr).decode(errors="replace"), "stdout": stdout.decode(errors="replace"),
            "stderr": stderr.decode(errors="replace"), "timed_out": False}


def run_command(cmd, session=None, timeout=DEFAULT_TIMEOUT_S, label=None, heard=None):
    """跑一条命令并记流水。给了 session 就在那个常驻 shell 里跑，否则起一个一次性的。
    heard：给别处边跑边听、叫停用的（runs.py）。"""
    heard = heard or Heard()
    timeout = max(1, min(int(timeout), MAX_TIMEOUT_S))
    started = time.time()
    result = _run_in_session(cmd, session, timeout, heard) if session else _run_once(cmd, timeout, heard)
    result = {**result, "ms": int((time.time() - started) * 1000)}
    output = result.get("output", "")
    with _journal_lock:
        _journal.appendleft({"ts": time.time(), "label": (label or cmd)[:300], "session": session,
                             "exit": result.get("exit"), "ms": result["ms"],
                             "out_len": len(output), "preview": output[:400]})
    return result


def _run_once(cmd, timeout, heard):
    proc = subprocess.Popen(["/bin/sh", "-c", cmd], cwd=WORKSPACE, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    why = _listen(proc, heard, timeout)
    if why != "done":
        processes.stop(proc)
        return heard.unfinished(why, f"timeout after {timeout}s")
    return {**heard.texts(), "timed_out": False, "exit": proc.returncode}


def _run_in_session(cmd, session, timeout, heard):
    deadline = time.time() + SESSION_WAIT_S
    while True:
        shell = _get_session(session)
        if not shell.busy.acquire(timeout=max(0, deadline - time.time())):
            return {**said(b"", b""), "exit": None,
                    "error": f"session {session} is busy with another command; "
                             "this command was NOT run (use another session or retry later)"}
        try:
            if heard.stopping.is_set():
                return heard.unfinished("stopped", "")
            if not shell.alive:   # 等锁期间上一条超时，shell 已作废：换新的
                continue
            result = shell.run(cmd, timeout, heard)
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
