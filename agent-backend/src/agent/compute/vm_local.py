"""自研 provider：Colima 容器 + compose + 沙箱守护进程；VPS 是同一套换个 docker 落点。

主沙箱的工作文件夹、技能库和留底不在这台机器里，在常开的存储服务那边（files_client.sandbox）：
沙箱醒来时挂上，睡下就放掉。所以看技能、存技能、留底都不用叫醒它。复制出来的那几台各带一份自己的盘。"""
import json
import os
import re

from agent.clients import docker_cli, edge_client, platform_client
from agent.compute.vm_base import VMProvider
from agent.storage import files_client


FORK_TIMEOUT_S = 120         # 起容器、灌数据


def _raise_if_error(r: dict) -> dict:
    if "error" in r:
        raise RuntimeError(r["error"])
    return r


class LocalProvider(VMProvider):
    """自研那一套：cell 是 Colima 里的容器（compose 命名 cell + docker
    动态 fork），命令与检查点经 edge -> sentinel 打到 cell 内的守护进程。"""

    name = "local"
    local_resources = True
    _HANDLE = "hatch-sandbox-"   # fork 句柄 = 容器名
    _SKILL_FILE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")   # 口径同 services/sandbox/app.py
    _CKPT = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")

    def manages(self, cell: str) -> bool:
        return True  # 本地 provider 是兜底：任何 compose cell 都归它管

    def _compose(self, verb: str, cell: str) -> str | None:
        """docker compose stop/start 一个 cell。成功返回 None，失败返回原因。
        fork 不在 compose 里，直接 docker start/stop（卷与容器都保留，休眠只释放内存）。"""
        try:
            docker_cli.run(*((verb, self.fork_handle(cell))
                             if cell.startswith("fork-") else ("compose", verb, cell)))
        except RuntimeError as exc:
            return str(exc)
        return None

    def start(self, cell: str) -> str | None:
        return self._compose("start", cell)

    def stop(self, cell: str) -> str | None:
        if platform_client.state(edge_client.url()) == "asleep":
            return None   # 整台都没开着，里面本来就什么都没在跑；不为了停它先把整台叫醒
        return self._compose("stop", cell)

    def wake_host(self, cell: str) -> bool:
        return platform_client.before(edge_client.url())

    def is_up(self, cell: str) -> bool | None:
        name = self.fork_handle(cell) if cell.startswith("fork-") else f"hatch-{cell}"
        try:
            return docker_cli.run("inspect", "-f", "{{.State.Running}}", name, timeout=5, look=True).strip() == "true"
        except RuntimeError:
            return None

    def read_files(self, cell: str) -> str | None:
        if not self.files_apart(cell):
            return None
        try:
            docker_cli.run("exec", f"hatch-{cell}", "ls", "/workspace", "/skills", timeout=10)
            return None
        except RuntimeError as exc:
            return str(exc)

    def probe(self, cell: str) -> dict:
        """经 edge 探一个 cell，返回里没有 error 就是通了。只看不动，不叫醒整台 VM。"""
        if cell == "sandbox" or cell.startswith(("fork-", self._HANDLE)):
            return edge_client.request(edge_client.env_path("/sandbox/journal", self._env_of(cell)), None,
                                       main_agent=True, method="GET", timeout=5, look=True)
        return edge_client.request(f"/received-{cell.removeprefix('peer-')}", None,
                                   main_agent=True, method="GET", timeout=5, look=True)

    def create(self, cell: str) -> dict:
        """命名 cell 是 compose 服务：up -d 即建并启动（幂等）。"""
        docker_cli.run("compose", "up", "-d", cell, timeout=FORK_TIMEOUT_S)
        return {"name": cell, "status": "running"}

    def destroy(self, cell: str) -> str | None:
        return (f"本地命名 cell {cell} 是 compose 部署的一部分，provider 不销毁；"
                "动态 fork 用 destroy_fork")

    def list_cells(self) -> list[str]:
        try:
            return docker_cli.run("ps", "--format", "{{.Names}}", timeout=30).split()
        except RuntimeError:
            return []

    # -- exec：cell 名即路由——sandbox 是主沙箱，fork 用编号或句柄都认 --
    def _env_of(self, cell: str) -> str:
        if cell == "sandbox":
            return "main"
        return "fork-" + cell.removeprefix(self._HANDLE) if cell.startswith(self._HANDLE) else cell

    def _sandbox(self, path: str, cell: str, obj: dict | None, timeout: int = 0) -> dict:
        # 逐跳时限各多留 5 秒（见 sentinel 的 call_sandbox），这里最宽：让沙箱自己报超时，不在半路掐断
        return edge_client.request(edge_client.env_path(path, self._env_of(cell)), obj, main_agent=True,
                                   method="GET" if obj is None else "POST", timeout=timeout + 15)

    def files_apart(self, cell: str) -> bool:
        return cell == "sandbox"

    def exec(self, cell: str, cmd: str, session: str | None = None,
             timeout: int = 15) -> dict:
        return self._ran(cell, self._sandbox("/sandbox/exec", cell, {"cmd": cmd, "session": session, "timeout": timeout}, timeout))

    def _ran(self, cell: str, r: dict) -> dict:
        """没拿到结果时看一眼：沙箱还开着，是别处的问题；不在了，就是跑到一半断的。"""
        cut = "error" in r and "output" not in r and self.is_up("sandbox" if cell == "sandbox" else self._env_of(cell)) is not True
        return {**r, "error": "沙箱在命令跑到一半时断了", "lost": True} if cut else r

    # -- 技能库：主沙箱的在存储服务那边，复制出来的由它自己的守护进程管 --
    def skills(self, cell: str) -> list[dict]:
        if self.files_apart(cell):
            return [{"name": i["name"], "bytes": i["size"]} for i in files_client.sandbox.list_dir("skills")["items"]
                    if i["type"] == "file"]
        return _raise_if_error(self._sandbox("/sandbox/skills", cell, None)).get("skills", [])

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        if self.files_apart(cell):
            if not self._SKILL_FILE.fullmatch(name):
                raise ValueError("bad skill name")
            files_client.sandbox.write(f"skills/{name}", content)
            return {"saved": name}
        return self._sandbox("/sandbox/skills", cell, {"name": name, "content": content})

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15) -> dict:
        return self._ran(cell, self._sandbox("/sandbox/skills/run", cell, {"name": name, "args": args, "timeout": timeout}, timeout))

    # -- 检查点：和文件在一起，只有主沙箱有 --
    def _files(self, cell: str) -> files_client.Area:
        if not self.files_apart(cell):
            raise RuntimeError("本地 provider 只有主沙箱有检查点")
        return files_client.sandbox

    def checkpoint(self, cell: str, name: str = "") -> dict:
        return self._files(cell).checkpoint(name)

    def list_checkpoints(self, cell: str) -> list[dict]:
        return self._files(cell).checkpoints()

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        """调用方先让沙箱睡下并按住它（vmops.restore）：不能在它跑着的时候把脚下的文件换掉。"""
        return self._files(cell).restore_checkpoint(checkpoint_id.removeprefix("sbx-"))

    # -- fork 机器活：compose 定义翻译 + 建卷 + 灌数据 + docker run --
    def _fork_run_args(self, cfg: dict, hexid: str, ws: str, skills: str) -> list[str]:
        """把 compose 里 sandbox 服务的定义翻成 docker run 参数，不另存一份。
        出现这里不认识的字段就报错：宁可 fork 不成，也不能悄悄少一条隔离设置。"""
        svc = cfg["services"]["sandbox"]
        unknown = {k for k, v in svc.items() if v} - {
            "build", "image", "container_name", "networks", "volumes", "environment",
            "restart", "read_only", "tmpfs", "cap_drop", "mem_limit", "cpus"}
        if unknown:
            raise RuntimeError(f"compose 的 sandbox 定义有 fork 还不支持的字段：{sorted(unknown)}")
        args = ["run", "-d", "--name", f"hatch-sandbox-{hexid}",
                "--label", f"hatch.fork=fork-{hexid}",
                "--network", cfg["networks"]["sandboxzone"]["name"],
                "--network-alias", f"sandbox-{hexid}",
                "-v", f"{ws}:/workspace", "-v", f"{skills}:/skills"]
        for k, v in (svc.get("environment") or {}).items():
            args += ["-e", f"{k}={v}"]
        for t in svc.get("tmpfs") or []:
            args += ["--tmpfs", t]
        for c in svc.get("cap_drop") or []:
            args += ["--cap-drop", c]
        if svc.get("read_only"):
            args.append("--read-only")
        for key, flag in (("restart", "--restart"), ("mem_limit", "--memory"), ("cpus", "--cpus")):
            if svc.get(key):
                args += [flag, str(svc[key])]
        return args + [svc["image"]]

    def _fork_fill(self, cfg: dict, checkpoint: str, ws: str, skills: str) -> None:
        """往两个新卷里灌数据：checkpoint 为空取主沙箱两个卷的当前内容，否则取归档。"""
        svc = cfg["services"]["sandbox"]
        if checkpoint:
            # 用沙箱镜像里的 python，不用 alpine 的 tar：busybox 不认归档里的
            # PAX 头，中文名和超长文件名会解错。包里的顶层就叫 workspace 和 skills
            docker_cli.run("run", "--rm", "-i", "--network", "none",
                           "-v", f"{ws}:/workspace", "-v", f"{skills}:/skills", svc["image"], "python3", "-c",
                           "import sys, tarfile; tarfile.open(fileobj=sys.stdin.buffer, mode='r|gz')"
                           ".extractall('/', filter='fully_trusted')",
                           stdin=files_client.sandbox.checkpoint_archive(checkpoint), timeout=FORK_TIMEOUT_S)
        else:
            source = {v["target"]: cfg["volumes"][v["source"]]["name"] for v in svc["volumes"]}
            docker_cli.run("run", "--rm", "--network", "none",
                           "-v", f"{source['/workspace']}:/from/ws:ro", "-v", f"{source['/skills']}:/from/skills:ro",
                           "-v", f"{ws}:/to/ws", "-v", f"{skills}:/to/skills",
                           "alpine", "sh", "-c",
                           "set -eo pipefail; for d in ws skills; do "
                           "tar -C /from/$d -cf - . | tar -C /to/$d -xpf -; done", timeout=FORK_TIMEOUT_S)

    def fork_handle(self, fork_id: str) -> str:
        return self._HANDLE + fork_id.removeprefix("fork-")

    def owns_handle(self, handle: str) -> bool:
        return handle.startswith(self._HANDLE)

    def parse_checkpoint(self, raw: str) -> str:
        cid = raw.strip().removeprefix("sbx-")
        if cid and not self._CKPT.fullmatch(cid):
            raise ValueError("from_checkpoint 格式不对：从 list_checkpoints 取 sandbox 的检查点 id，或留空。")
        return cid

    def _volumes(self, handle: str) -> tuple[str, str]:
        fork_id = self._env_of(handle)
        return f"{fork_id}-ws", f"{fork_id}-skills"

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        ws, skills = self._volumes(handle)
        cfg = json.loads(docker_cli.run("compose", "config", "--format", "json", "sandbox"))
        run_args = self._fork_run_args(cfg, handle.removeprefix(self._HANDLE), ws, skills)
        for vol in (ws, skills):
            docker_cli.run("volume", "create", "--label", f"hatch.fork={self._env_of(handle)}", vol)
        self._fork_fill(cfg, self.parse_checkpoint(from_checkpoint), ws, skills)
        docker_cli.run(*run_args)
        return handle

    def destroy_fork(self, handle: str) -> None:
        docker_cli.run("rm", "-f", handle)
        docker_cli.run("volume", "rm", "-f", *self._volumes(handle))


class VpsProvider(LocalProvider):
    """同一套自研栈，部署在远端 VPS 上（deploy/vps/hatch-vps.sh）。
    机器动作与 LocalProvider 完全相同，差别只有 docker/compose 指向哪里：
    DOCKER_HOST 是隧道转发过来的 socket，compose 定义取部署时那份 stack.env。
    端点（EDGE_URL、HOME_API_URL、SANDBOX_FILES_URL、LOGINAGENT_URL、DATABASE_URL）沿用既有变量，
    由 `hatch-vps.sh consume on` 一并写好。

    缺配置就拒绝启动，绝不回落到本机默认值：半套指 VPS、半套指本机时，
    停机和建 fork 会落到生产栈上。"""

    name = "vps"

    def __init__(self):
        host = os.environ.get("DOCKER_HOST", "")
        self._stack_env = os.environ.get("VPS_STACK_ENV", "")
        if not host or host == docker_cli.DEFAULT_HOST:
            raise RuntimeError("VM_BACKEND=vps 但 DOCKER_HOST 没指向 VPS；"
                               "用 deploy/vps/hatch-vps.sh consume <目标> on 配置")
        if not os.path.isfile(self._stack_env):
            raise RuntimeError("VM_BACKEND=vps 但 VPS_STACK_ENV 不是有效文件")
        missing = [k for k in ("EDGE_URL", "HOME_API_URL", "SANDBOX_FILES_URL", "LOGINAGENT_URL",
                               "DATABASE_URL") if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"VM_BACKEND=vps 缺配置：{', '.join(missing)}")
