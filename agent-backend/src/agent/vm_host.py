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
_DRAIN_S = 0.3                     # 命令本身结束后，再等这么久收尾巴上的输出


def workspace() -> pathlib.Path:
    return pathlib.Path(os.environ.get("HOST_WORKSPACE") or pathlib.Path.home() / "hatch-local-workspace")


def _clean_env() -> dict:
    """只给日常要用的几个变量。后端自己的环境里有库连接串和各种口令，一个都不带过去。"""
    keep = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR") if k in os.environ}
    return {**keep, "SHELL": "/bin/bash", "LANG": "en_US.UTF-8",
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"}


def _collect(p: subprocess.Popen, timeout: float) -> tuple[bytes, str]:
    """边跑边读，返回 (开头那段输出, 没正常跑完的原因)。"""
    kept, total, fd = b"", 0, p.stdout.fileno()
    deadline, ended = time.monotonic() + timeout, None
    while True:
        now = time.monotonic()
        if ended is None and p.poll() is not None:
            ended = now
        if ended is not None and now - ended > _DRAIN_S:   # 它留下的后台进程还占着输出，不等了
            return kept, ""
        if ended is None and now > deadline:
            return kept, f"timed out after {timeout:g}s"
        if not select.select([fd], [], [], 0.05)[0]:
            continue
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        kept += chunk[:max(0, MAX_OUTPUT * 4 - len(kept))]
        total += len(chunk)
        if total > READ_LIMIT:
            return kept, "输出太多，已停掉"
    try:
        p.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return kept, f"timed out after {timeout:g}s"
    return kept, ""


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
        p = subprocess.Popen(["/bin/bash", "-c", cmd], cwd=home, env=_clean_env(), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            raw, why = _collect(p, timeout)
        finally:
            _kill_group(p)
            p.stdout.close()
            p.wait()
        text = raw.decode(errors="replace")
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n…（输出过长，已截断）"
        out = {"exit": None if why else p.returncode, "output": text, "ms": int((time.monotonic() - t0) * 1000)}
        return {**out, "error": why} if why else out
