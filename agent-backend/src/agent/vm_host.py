"""本地电脑端：命令直接在后端所在的这台 Mac 上跑，不在沙箱里。

后端本来就跑在用户的 Mac 上，所以这里只是起一个子进程，没有连接器（教学简化，见 docs/compute-switch.md）。
它不是隔离环境：命令有这个 Mac 账号的全部权限，拦住它的只有上层的审批（性质 host，见 policy/approval.py）。
每条命令各自独立：从专用文件夹开始，cwd、变量、后台进程都不留到下一条。
"""
import os
import pathlib
import select
import signal
import subprocess
import sys
import time

from agent.vm_base import VMProvider

MAX_OUTPUT = 8000                  # 与沙箱守护进程一致，超过就截断
READ_LIMIT = 20 * 1024 * 1024      # 刷屏的命令读到这么多就停掉，不把内存撑满
# 后端进程里的库会在起子进程的那一瞬往标准错误写自己的日志（grpc，真页面上见过），会混进命令的输出。
# 所以先把两路输出丢掉，等 bash 起来了再各接到专门的管道上。
_LAUNCH = 'eval "exec 1>&$1 2>&$2 $1>&- $2>&-"; exec /bin/bash -c "$0"'
_DRAIN_S = 0.3                     # 命令本身结束后，再等这么久收尾巴上的输出


def workspace() -> pathlib.Path:
    return pathlib.Path(os.environ.get("HOST_WORKSPACE") or pathlib.Path.home() / "hatch-local-workspace")


def _clean_env() -> dict:
    """只给日常要用的几个变量。后端自己的环境里有库连接串和各种口令，一个都不带过去。"""
    keep = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR") if k in os.environ}
    return {**keep, "SHELL": "/bin/bash", "LANG": "en_US.UTF-8",
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"}


class _Output:
    """两路输出：各留开头一段，另按到达先后留一份合在一起的。"""

    def __init__(self):
        self.kept = {"output": b"", "stdout": b"", "stderr": b""}
        self.total = 0

    def add(self, stream: str, chunk: bytes) -> None:
        self.total += len(chunk)
        for name in ("output", stream):
            self.kept[name] += chunk[:max(0, MAX_OUTPUT * 4 - len(self.kept[name]))]

    def texts(self) -> dict:
        texts = {name: raw.decode(errors="replace") for name, raw in self.kept.items()}
        cut = {name: text[:MAX_OUTPUT] + "\n…（输出过长，已截断）" if len(text) > MAX_OUTPUT else text
               for name, text in texts.items()}
        return {**cut, "truncated": cut != texts}


def _collect(p: subprocess.Popen, streams: dict[int, str], timeout: float) -> tuple[_Output, str, bool]:
    """边跑边读，返回 (输出, 没正常跑完的原因, 是不是超时)。streams = {管道: stdout 或 stderr}。"""
    out, left = _Output(), dict(streams)
    late = f"timed out after {timeout:g}s"
    deadline, ended = time.monotonic() + timeout, None
    while left:
        now = time.monotonic()
        if ended is None and p.poll() is not None:
            ended = now
        if ended is not None and now - ended > _DRAIN_S:   # 它留下的后台进程还占着输出，不等了
            return out, "", False
        if ended is None and now > deadline:
            return out, late, True
        for fd in select.select(list(left), [], [], 0.05)[0]:
            chunk = os.read(fd, 65536)
            if chunk:
                out.add(left[fd], chunk)
            else:
                del left[fd]
        if out.total > READ_LIMIT:
            return out, "输出太多，已停掉", False
    try:
        p.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return out, late, True
    return out, "", False


def _kill_group(p: subprocess.Popen) -> None:
    """连它起的后台进程一起停掉：不在用户电脑上留东西跑着。"""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):   # 都已经自己结束了
        return


class HostProvider(VMProvider):
    """只有 exec。检查点、复制、脚本型技能都是沙箱那一端的能力，这里没有。"""

    name = "host"

    def manages(self, cell: str) -> bool:
        return cell == "host"

    def missing(self) -> str:
        return "" if sys.platform == "darwin" else "后端不在 Mac 上跑，没有本地电脑可用"

    def is_up(self, cell: str) -> bool | None:
        return not self.missing()

    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15) -> dict:
        home = workspace()
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        t0 = time.monotonic()
        (out_r, out_w), (err_r, err_w) = os.pipe(), os.pipe()
        try:
            p = subprocess.Popen(["/bin/bash", "-c", _LAUNCH, cmd, str(out_w), str(err_w)], cwd=home, env=_clean_env(),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 pass_fds=(out_w, err_w), start_new_session=True)
        except OSError:
            os.close(out_r)
            os.close(err_r)
            raise
        finally:
            os.close(out_w)
            os.close(err_w)
        try:
            said, why, timed_out = _collect(p, {out_r: "stdout", err_r: "stderr"}, timeout)
        finally:
            _kill_group(p)
            os.close(out_r)
            os.close(err_r)
            p.wait()
        return {"exit": None if why else p.returncode, **said.texts(), "timed_out": timed_out,
                "ms": int((time.monotonic() - t0) * 1000), **({"error": why} if why else {})}
