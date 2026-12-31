"""把主沙箱复制一台：按 compose 里 sandbox 的定义起一个同样的容器，文件抄一份放在它自己的两个卷里。

登记、数量上限在 Agent 那边（agent/compute/forks.py）。"""
import json

from integrations.hatchos import docker_cli
from integrations.r2 import files_client

PREFIX = "hatch-sandbox-"    # 复制出来的那台：容器名 = 它 + 编号，也就是给 Agent 的句柄
_TIMEOUT_S = 120             # 起容器、灌数据


def fork_id(handle: str) -> str:
    return "fork-" + handle.removeprefix(PREFIX)


def _volumes(handle: str) -> tuple[str, str]:
    return f"{fork_id(handle)}-ws", f"{fork_id(handle)}-skills"


def copy(handle: str, checkpoint: str) -> None:
    """checkpoint 为空就抄现在的样子。"""
    ws, skills = _volumes(handle)
    cfg = json.loads(docker_cli.run("compose", "config", "--format", "json", "sandbox"))
    run_args = _run_args(cfg, handle, ws, skills)
    for volume in (ws, skills):
        docker_cli.run("volume", "create", "--label", f"hatch.fork={fork_id(handle)}", volume)
    _fill(cfg, checkpoint, ws, skills)
    docker_cli.run(*run_args)


def destroy(handle: str) -> None:
    """连它的文件一起删；本来就没有也算成功。"""
    docker_cli.run("rm", "-f", handle)
    docker_cli.run("volume", "rm", "-f", *_volumes(handle))


def _run_args(cfg: dict, handle: str, ws: str, skills: str) -> list[str]:
    """把 compose 里 sandbox 服务的定义翻成 docker run 参数，不另存一份。
    出现这里不认识的字段就报错：宁可 fork 不成，也不能悄悄少一条隔离设置。"""
    svc = cfg["services"]["sandbox"]
    unknown = {k for k, v in svc.items() if v} - {
        "build", "image", "container_name", "networks", "volumes", "environment",
        "depends_on", "restart", "read_only", "tmpfs", "cap_drop", "cap_add", "security_opt", "dns",
        "mem_limit", "cpus", "pids_limit"}
    if unknown:
        raise RuntimeError(f"compose 的 sandbox 定义有 fork 还不支持的字段：{sorted(unknown)}")
    args = ["run", "-d", "--name", handle,
            "--label", f"hatch.fork={fork_id(handle)}",
            "--network", cfg["networks"]["sandboxzone"]["name"],
            "--network-alias", f"sandbox-{handle.removeprefix(PREFIX)}",
            "-v", f"{ws}:/workspace", "-v", f"{skills}:/skills"]
    for k, v in (svc.get("environment") or {}).items():
        args += ["-e", f"{k}={v}"]
    for v in svc["volumes"]:   # 只读的（工具盘）跟着带上；工作文件夹和技能是上面那两份自己的，别的（家目录、安装包缓存）不带
        if v.get("read_only"):
            args += ["-v", f"{cfg['volumes'][v['source']]['name']}:{v['target']}:ro"]
    for key, flag in (("tmpfs", "--tmpfs"), ("cap_drop", "--cap-drop"), ("cap_add", "--cap-add"),
                      ("security_opt", "--security-opt"), ("dns", "--dns")):
        for value in svc.get(key) or []:
            args += [flag, value]
    if svc.get("read_only"):
        args.append("--read-only")
    for key, flag in (("restart", "--restart"), ("mem_limit", "--memory"), ("cpus", "--cpus"),
                      ("pids_limit", "--pids-limit")):
        if svc.get(key):
            args += [flag, str(svc[key])]
    return args + [svc["image"]]


def _fill(cfg: dict, checkpoint: str, ws: str, skills: str) -> None:
    """往两个新卷里灌数据：checkpoint 为空取主沙箱两个卷的当前内容，否则取归档。"""
    svc = cfg["services"]["sandbox"]
    if checkpoint:
        # 用沙箱镜像里的 python，不用 alpine 的 tar：busybox 不认归档里的
        # PAX 头，中文名和超长文件名会解错。包里的顶层就叫 workspace 和 skills
        docker_cli.run("run", "--rm", "-i", "--network", "none",
                       "-v", f"{ws}:/workspace", "-v", f"{skills}:/skills", svc["image"], "python3", "-c",
                       "import sys, tarfile; tarfile.open(fileobj=sys.stdin.buffer, mode='r|gz')"
                       ".extractall('/', filter='fully_trusted')",
                       stdin=files_client.sandbox.checkpoint_archive(checkpoint), timeout=_TIMEOUT_S)
    else:
        # 本机的是已经挂好的文件夹（storage/r2.yml），VPS 的是卷
        source = {v["target"]: cfg["volumes"].get(v["source"], {}).get("name", v["source"]) for v in svc["volumes"]}
        docker_cli.run("run", "--rm", "--network", "none",
                       "-v", f"{source['/workspace']}:/from/ws:ro", "-v", f"{source['/skills']}:/from/skills:ro",
                       "-v", f"{ws}:/to/ws", "-v", f"{skills}:/to/skills",
                       "alpine", "sh", "-c",
                       "set -eo pipefail; for d in ws skills; do "
                       "tar -C /from/$d -cf - . | tar -C /to/$d -xpf -; done", timeout=_TIMEOUT_S)
