"""执行器：以低权限账号跑一条命令。装在 /usr/local/libexec/hatch-connector（root 所有，改它要管理员密码）。

连接器（主人的账号）经 sudo 起它，一次一条：标准输入第一行是 {command, params, timeout_ms}，
标准输出是一行 {ok, payload | error}，形状照 meta/muse-gadget-sdk 的 executor.py。
标准输入在命令跑完前关掉 = 连接器没了，整组停掉。只用标准库，要能在系统自带的 Python 3.9 上跑。
"""
import base64
import hashlib
import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import time

DEFAULT_TIMEOUT_S = 120
MAX_TIMEOUT_S = 600
MAX_OUTPUT_BYTES = 96 * 1024   # 每路输出；连同信封不超过单条消息的 256 KB
MAX_CHUNK_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 256 * 1024
DRAIN_S = 0.3
WORKSPACE = os.environ.get("HATCH_WORKSPACE") or "/Users/Shared/hatch-workspace"
SAFE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"


class Refused(Exception):
    """参数不对，原因直接给人看。"""


def child_env():
    home = os.path.expanduser("~")
    return {"HOME": home, "TMPDIR": os.path.join(home, "tmp"), "SHELL": "/bin/bash", "LANG": "en_US.UTF-8",
            "PATH": SAFE_PATH}


# ---------------------------------------------------------------- system.run
def clip(data):
    cut = len(data) > MAX_OUTPUT_BYTES
    text = data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
    while len(json.dumps(text)) - 2 > MAX_OUTPUT_BYTES:   # 中文转义后会变长，按转义后的大小算
        text, cut = text[:len(text) * 3 // 4], True
    return text, cut


def kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return


def collect(proc, timeout_s):
    """边跑边读到命令结束。返回 (两路输出, 超时了没有)；连接器没了就整组停掉并退出。"""
    kept = {proc.stdout: bytearray(), proc.stderr: bytearray()}
    watching, deadline, ended = [proc.stdout, proc.stderr, sys.stdin], time.monotonic() + timeout_s, None
    while True:
        now = time.monotonic()
        if ended is None and proc.poll() is not None:
            ended = now
        if ended is not None and (now - ended > DRAIN_S or watching == [sys.stdin]):
            return kept, False
        if ended is None and now > deadline:
            return kept, True
        for pipe in select.select(watching, [], [], 0.05)[0]:
            data = os.read(pipe.fileno(), 65536)
            if not data and pipe is sys.stdin:
                kill_group(proc)
                sys.exit(1)
            if not data:
                watching.remove(pipe)
            elif pipe is not sys.stdin:
                kept[pipe] += data[:max(0, MAX_OUTPUT_BYTES + 1 - len(kept[pipe]))]


def system_run(params, timeout_ms):
    command = params.get("command")
    if not isinstance(command, str) or not command.strip():
        raise Refused("command is required")
    timeout_s = min(max(int(params.get("timeout_ms") or timeout_ms or DEFAULT_TIMEOUT_S * 1000), 1) / 1000, MAX_TIMEOUT_S)
    started = time.monotonic()
    proc = subprocess.Popen(["/bin/bash", "-c", command], cwd=params.get("cwd") or WORKSPACE, env=child_env(),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            bufsize=0, start_new_session=True)
    try:
        kept, timed_out = collect(proc, timeout_s)
    finally:
        kill_group(proc)   # 连它留下的后台进程一起停掉
        proc.wait()
    out, out_cut = clip(bytes(kept[proc.stdout]))
    err, err_cut = clip(bytes(kept[proc.stderr]))
    return {"stdout": out, "stderr": err, "exit_code": None if timed_out else proc.returncode, "timed_out": timed_out,
            "truncated": out_cut or err_cut, "duration_ms": int((time.monotonic() - started) * 1000)}


# ---------------------------------------------------------------- file.read / file.write
def absolute(params):
    path = params.get("path")
    if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
        raise Refused("path must be absolute")
    return path


def file_read(params, _timeout_ms):
    path, offset = absolute(params), int(params.get("offset") or 0)
    limit = min(int(params.get("limit") or MAX_CHUNK_BYTES), MAX_CHUNK_BYTES)
    if offset < 0 or limit <= 0:
        raise Refused("offset must be >= 0 and limit > 0")
    if not os.path.isfile(path):   # 命名管道一类会一直卡住
        raise Refused("not a regular file")
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        f.seek(offset)
        data = f.read(limit + 1)
    eof, data = len(data) <= limit, data[:limit]
    return {"path": path, "size": size, "offset": offset, "next_offset": offset + len(data), "eof": eof,
            "data_b64": base64.b64encode(data).decode()}


def file_write(params, _timeout_ms):
    """分块写进旁边的临时文件，最后一块到齐、核对过 sha256 才整体换上去。"""
    path, offset = absolute(params), int(params.get("offset") or 0)
    data = base64.b64decode(params.get("data_b64") or "", validate=True)
    if len(data) > MAX_CHUNK_BYTES:
        raise Refused("chunk larger than %d bytes" % MAX_CHUNK_BYTES)
    head, tail = os.path.split(path)
    if tail in ("", ".", "..") or offset < 0:
        raise Refused("path must name a file and offset must be >= 0")
    if params.get("create_parents"):
        os.makedirs(head, exist_ok=True)
    part = os.path.join(head, ".hatch-%s.part" % hashlib.sha256(path.encode()).hexdigest()[:16])
    if offset == 0 and os.path.lexists(part):
        os.unlink(part)
    flags = os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if offset == 0 else 0)
    with os.fdopen(os.open(part, flags, 0o644), "r+b") as f:
        size = f.seek(0, os.SEEK_END)
        if size != offset:
            raise Refused("expected offset %d, got %d" % (size, offset))
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        if not params.get("final"):
            return {"path": path, "received": offset + len(data), "complete": False}
        f.seek(0)
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    want = params.get("sha256")
    if want and str(want).lower() != digest.hexdigest():
        os.unlink(part)
        raise Refused("sha256 mismatch; write discarded")
    if params.get("overwrite", True):
        os.replace(part, path)
    else:
        try:
            os.link(part, path)   # 已经有同名文件就失败，不会盖掉
        finally:
            os.unlink(part)
    return {"path": path, "size": offset + len(data), "sha256": digest.hexdigest(), "complete": True}


# ---------------------------------------------------------------- device.health
def sysctl(name):
    return subprocess.run(["/usr/sbin/sysctl", "-n", name], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=5).stdout.strip()


def device_health(_params, _timeout_ms):
    disk = shutil.disk_usage("/")
    boot = sysctl("kern.boottime").partition("sec = ")[2].split(",")[0]
    return {"hostname": socket.gethostname(), "account": os.path.basename(os.path.expanduser("~")), "uid": os.getuid(),
            "os_version": sysctl("kern.osproductversion"), "model": sysctl("hw.model"),
            "uptime_s": int(time.time()) - int(boot) if boot.isdigit() else None,
            "load": [round(x, 2) for x in os.getloadavg()],
            "memory_mb": {"total": int(sysctl("hw.memsize") or 0) // 1048576},
            "disk_gb": {"total": round(disk.total / 1e9, 1), "free": round(disk.free / 1e9, 1)}}


COMMANDS = {"system.run": system_run, "file.read": file_read, "file.write": file_write,
            "device.health": device_health}


def main():
    os.umask(0o022)
    line = b""
    while not line.endswith(b"\n"):   # 逐字节读：不能把后面的「标准输入关了」这个信号吃进缓冲
        byte = os.read(0, 1)
        if not byte or len(line) > MAX_REQUEST_BYTES:
            sys.exit(2)
        line += byte
    try:
        request = json.loads(line)
        handler = COMMANDS.get(request.get("command"))
        if handler is None:
            raise Refused("unsupported command: %s" % request.get("command"))
        result = {"ok": True, "payload": handler(request.get("params") or {}, request.get("timeout_ms"))}
    except Exception as exc:
        result = {"ok": False, "error": str(exc) if isinstance(exc, Refused) else "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
