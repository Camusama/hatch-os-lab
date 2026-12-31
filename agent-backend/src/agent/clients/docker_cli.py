"""docker 命令的唯一出口。

hatch 栈的 docker 落点只在这里定：读 DOCKER_HOST，没有就用专用 VM ~/.colima-hatch，
绝不依赖系统默认 docker context（那是 homelab 的日常指向，不许动）。
VM_BACKEND=vps 时改指远端，compose 变量以部署时那份 stack.env 为准。
"""
import os
import pathlib
import subprocess

from agent.clients import platform_client

REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
DEFAULT_HOST = "unix://" + str(pathlib.Path.home() / ".colima-hatch/default/docker.sock")
STORAGE_HOST = "unix://" + str(pathlib.Path.home() / ".colima-hatch/fs/docker.sock")   # 存储那台，一直开着；这里只看不动


def env() -> dict:
    out = dict(os.environ)
    out["DOCKER_HOST"] = os.environ.get("DOCKER_HOST") or DEFAULT_HOST
    if os.environ.get("VM_BACKEND", "").strip().lower() == "vps":
        # stack.env 里每个变量都以它为准：compose 里进程环境优先于 env 文件，
        # 本进程恰好有同名变量时，解析结果会和 VPS 上那份不一致
        with open(os.environ["VPS_STACK_ENV"], encoding="utf-8") as f:
            for line in f:
                k, eq, v = line.strip().partition("=")
                if eq and not k.startswith("#"):
                    out[k] = v[1:-1] if v[:1] == v[-1:] == "'" and len(v) > 1 else v
    return out


def run(*args: str, timeout: float = 60, merge: bool = False, look: bool = False,
        host: str = "", stdin: bytes | None = None) -> str:
    """跑一条 docker 命令，返回 stdout（merge 时连 stderr 一起）；失败抛 RuntimeError。
    整台 VM 睡着时先等它醒；look=True 是只看一眼的，不叫醒它，睡着就直接失败。
    host：不看装沙箱的那台，改看这个落点。"""
    where = {**env(), **({"DOCKER_HOST": host} if host else {})}
    if not look and where["DOCKER_HOST"] == DEFAULT_HOST:
        platform_client.ensure_awake()
    try:
        p = subprocess.run(["docker", *args], cwd=REPO_ROOT, env=where, timeout=timeout, input=stdin,
                           stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT if merge else subprocess.PIPE)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"docker {args[0]}：{exc}"[:300]) from exc
    out, err = ((b or b"").decode("utf-8", "replace") for b in (p.stdout, p.stderr))
    if p.returncode:
        raise RuntimeError(f"docker {args[0]}：{(err or out).strip()[-300:] or p.returncode}")
    return out
