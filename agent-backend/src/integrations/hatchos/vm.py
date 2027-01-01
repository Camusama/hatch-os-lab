"""HatchOS VM：这台 Mac 上的 Colima 容器，按 compose 部署；命令经 edge → sentinel 到沙箱里的守护进程。

主沙箱的家目录 ~ 是 R2 上的一块盘（vm_disk.py）：容器换了、虚拟机换了，装在 ~ 里的工具、登录文件、/workspace、/skills 都在。
复制出来的那几台各带一份自己的盘（vm_copy.py）。同伴等别的容器也归这里开和停。"""
import json
import logging
import pathlib
import re
import tempfile
import time

from integrations.hatchos import docker_cli, edge_client, listening, platform_client, vm_copy
from integrations.hatchos.vm_disk import BOX, MountedHome
from integrations.machine_files import CHANGES, MachineFiles
from integrations.provider import VMProvider, new_save_id

_log = logging.getLogger(__name__)
_FILES_TOOL = (pathlib.Path(__file__).resolve().parents[4] / "services/runner/hatch_files.py").read_text()


def _raise_if_error(r: dict) -> dict:
    if "error" in r:
        raise RuntimeError(r["error"])
    return r


class HatchOSVM(VMProvider):
    """cell 名是 compose 里的服务名；复制出来的用编号（fork-…）或句柄（容器名）都认。"""

    name = "local"
    local_resources = True
    _SKILL_FILE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")   # 口径同 services/sandbox/app.py

    def __init__(self):
        self._home = MountedHome(self._wait_answering)

    # -- 开和停 --
    def _compose(self, verb: str, cell: str) -> str | None:
        """docker compose stop/start 一个 cell。成功返回 None，失败返回原因。
        fork 不在 compose 里，直接 docker start/stop（卷与容器都保留，休眠只释放内存）。"""
        try:
            docker_cli.run(*((verb, self.fork_handle(cell))
                             if cell.startswith("fork-") else ("compose", verb, cell)))
        except RuntimeError as exc:
            return str(exc)
        return None

    def _wait_answering(self) -> None:
        """刚起来的沙箱要过一会儿才接命令。"""
        deadline = time.monotonic() + 15
        while "error" in self._sandbox("/sandbox/skills", "sandbox", None):
            if time.monotonic() > deadline:
                raise RuntimeError("沙箱重启之后没有应答")
            time.sleep(0.3)

    def start(self, cell: str) -> str | None:
        if self.files_apart(cell):
            try:
                self._home.ready()
            except RuntimeError as exc:
                return str(exc)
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
        if cell == "sandbox" or cell.startswith(("fork-", vm_copy.PREFIX)):
            return edge_client.request(edge_client.env_path("/sandbox/journal", self._env_of(cell)), None,
                                       main_agent=True, method="GET", timeout=5, look=True)
        return edge_client.request(f"/received-{cell.removeprefix('peer-')}", None,
                                   main_agent=True, method="GET", timeout=5, look=True)

    # -- exec：cell 名即路由——sandbox 是主沙箱，fork 用编号或句柄都认 --
    def _env_of(self, cell: str) -> str:
        if cell == "sandbox":
            return "main"
        return vm_copy.fork_id(cell) if cell.startswith(vm_copy.PREFIX) else cell

    def _sandbox(self, path: str, cell: str, obj: dict | None, timeout: int = 0) -> dict:
        # 逐跳时限各多留 5 秒（见 sentinel 的 call_sandbox），这里最宽：让沙箱自己报超时，不在半路掐断
        return edge_client.request(edge_client.env_path(path, self._env_of(cell)), obj, main_agent=True,
                                   method="GET" if obj is None else "POST", timeout=timeout + 15)

    def files_apart(self, cell: str) -> bool:
        return cell == "sandbox"

    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15,
             run_id: str = "", tell=None) -> dict:
        return self._run(cell, "/sandbox/exec", {"cmd": cmd, "session": session, "timeout": timeout}, run_id, tell)

    def _run(self, cell: str, path: str, body: dict, run_id: str, tell) -> dict:
        def go() -> dict:
            return listening.run(lambda p, b, s: self._sandbox(p, cell, b, s), lambda: self._up(cell), path, body, run_id, tell)
        return self._home.around(go) if self.files_apart(cell) else go()

    def _up(self, cell: str) -> bool:
        return self.is_up("sandbox" if cell == "sandbox" else self._env_of(cell)) is True

    def stop_command(self, cell: str, run_id: str) -> bool:
        return self._up(cell) and _raise_if_error(self._sandbox("/sandbox/stop", cell, {"run_id": run_id}, 5)).get("stopped", False)

    # -- 文件：在沙箱里看和改，所以要它醒着 --
    def files(self, cell: str) -> MachineFiles:
        if not self.files_apart(cell):
            raise RuntimeError("复制出来的沙箱，文件只能用命令看和改")
        return MachineFiles(self._files_do, self._fetch, "R2 上的一块盘，挂成沙箱里的 ~")

    def _files_do(self, asked: dict) -> str:
        """这个小程序从命令行整个递进去，不留在沙箱里；要做的事从标准输入给，不受参数长度限制。"""
        self._home.ready(sandbox_up=True)
        said = docker_cli.run("exec", "-i", BOX, "python3", "-I", "-c", _FILES_TOOL, "-",
                              stdin=json.dumps(asked, ensure_ascii=False).encode())
        unsaved = self._home.unsaved() if asked["op"] in CHANGES else ""
        if unsaved:
            _log.warning("HatchOS VM 的文件改好了，%s", unsaved)
        return said

    @staticmethod
    def _fetch(path: str):
        whole = tempfile.TemporaryFile()
        docker_cli.run("exec", BOX, "cat", "--", path, save_to=whole)
        whole.seek(0)
        return whole

    # -- 技能库：主沙箱的就是 ~/skills 里的文件，复制出来的由它自己的守护进程管 --
    def skills(self, cell: str) -> list[dict]:
        if self.files_apart(cell):
            return self.files(cell).skills()
        return _raise_if_error(self._sandbox("/sandbox/skills", cell, None)).get("skills", [])

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        if self.files_apart(cell):
            if not self._SKILL_FILE.fullmatch(name):
                raise ValueError("bad skill name")
            self.files(cell).write(f"skills/{name}", content)
            return {"saved": name}
        return self._sandbox("/sandbox/skills", cell, {"name": name, "content": content})

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15,
                  run_id: str = "", tell=None) -> dict:
        return self._run(cell, "/sandbox/skills/run", {"name": name, "args": args, "timeout": timeout}, run_id, tell)

    # -- 检查点：~ 整个另存一份，只有主沙箱有 --
    def _own_home(self, cell: str) -> MountedHome:
        if not self.files_apart(cell):
            raise RuntimeError("复制出来的沙箱不能留底，只有主沙箱能")
        return self._home

    def checkpoint(self, cell: str, name: str = "") -> dict:
        save_id = new_save_id()
        self._own_home(cell).save(save_id, name)
        return {"id": save_id, "name": name}

    def list_checkpoints(self, cell: str) -> list[dict]:
        return self._own_home(cell).saves()

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        """调用方先让沙箱睡下并按住它（vmops.restore）：不能在它跑着的时候把脚下的文件换掉。"""
        self._own_home(cell).restore(self.parse_checkpoint(checkpoint_id))
        return {"restored": checkpoint_id}

    # -- 复制 --
    def fork_handle(self, fork_id: str) -> str:
        return vm_copy.PREFIX + fork_id.removeprefix("fork-")

    def owns_handle(self, handle: str) -> bool:
        return handle.startswith(vm_copy.PREFIX)

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        with tempfile.TemporaryFile() as package:
            self._home.pack(self.parse_checkpoint(from_checkpoint), package)
            package.seek(0)
            vm_copy.copy(handle, package)
        return handle

    def destroy_fork(self, handle: str) -> None:
        vm_copy.destroy(handle)
