"""主沙箱的家目录 ~：和 E2B 一样，整个是 R2 上的一块盘（各用各的）。由旁边的 hatch-home 容器挂好（services/homedisk），
沙箱启动时接过去当 /root。

凭证只在那个容器里，沙箱拿不到；快到期就地换新的，不用重启谁。那个容器重启过，沙箱手里的挂载就作废了，要跟着重启。"""
import logging
import threading

from integrations.hatchos import docker_cli
from integrations.home_disk import HomeDisk
from integrations.r2 import disk_client

_log = logging.getLogger(__name__)
MOUNTER = "hatch-home"
HOME = "/export/live/home"   # 在那个容器里挂在哪；外面是 /mnt/hatch-home/live/home
BOX = "hatch-sandbox"


def _since(name: str) -> str:
    """这个容器从什么时候开到现在；没开着、没有它，是空的。"""
    return docker_cli.run("ps", "-q", "--filter", f"name=^{name}$") and docker_cli.run(
        "inspect", "-f", "{{.State.StartedAt}}", name, timeout=15).strip()


class MountedHome:
    def __init__(self, wait_answering):
        """wait_answering：重启沙箱之后，等到它又能接命令。"""
        self._wait_answering = wait_answering
        self._disk = HomeDisk(disk_client.hatchos_home, self._root, self._put, user="root", at=HOME, disk_only=True)
        self._since = self._machine = ""   # 挂盘的容器哪次启动的，它这台机器的编号
        self._lock = threading.Lock()

    @staticmethod
    def _root(_, command: str, timeout: int = 60) -> str:
        return docker_cli.run("exec", MOUNTER, "sh", "-c", command, timeout=timeout)

    @staticmethod
    def _put(_, path: str, text: str) -> None:
        docker_cli.run("exec", "-i", MOUNTER, "sh", "-c", f"cat > {path}", stdin=text.encode())

    def _mount(self) -> bool:
        """挂着、凭证够用。返回沙箱手里那份是不是作废了。"""
        since = _since(MOUNTER)
        if not since:
            docker_cli.run("compose", "up", "-d", "--no-recreate", "home", timeout=120)
            since = _since(MOUNTER)
        if since != self._since:
            self._disk.forget()
            self._machine = self._root(None, "cat /opt/hatch/machine").strip()
            self._since = since
        # 换了编号，就是原来那块缓存盘没了。这一端只有这一台，旧的那台不可能还在写
        mounted_again = self._disk.make_ready(None, self._machine, is_gone=lambda machine: True)
        if not docker_cli.run("ps", "-aq", "--filter", f"name=^{BOX}$"):   # 新的一台：挂好了才建得出来
            docker_cli.run("compose", "create", "sandbox", timeout=120)
        return mounted_again or since > _since(BOX)

    def ready(self, sandbox_up: bool = False) -> None:
        """sandbox_up：沙箱开着，它手里那份要是作废了就重启它。"""
        with self._lock:
            stale = self._mount()
            if stale and sandbox_up:
                docker_cli.run("compose", "restart", "sandbox")
                self._wait_answering()

    def around(self, run) -> dict:
        """跑之前确认家目录在，跑完等改动都进了 R2。"""
        try:
            self.ready(sandbox_up=True)
        except (RuntimeError, ValueError) as exc:
            return {"error": f"没有执行：{str(exc)[:300]}"}
        result = run()
        unsaved = self.unsaved()
        return {**result, "error": "；".join(p for p in (result.get("error"), unsaved) if p)} if unsaved else result

    def unsaved(self) -> str:
        return self._disk.unsaved(None, self._machine)

    # -- 留底：~ 整个另存一份，在同一块盘里 --
    def save(self, save_id: str, label: str) -> None:
        self.ready()
        self._disk.save(None, save_id, label)

    def saves(self) -> list[dict]:
        self.ready()
        return self._disk.saves(None)

    def restore(self, save_id: str) -> None:
        """沙箱要先睡下：换的是它脚下的整个家目录。"""
        self.ready()
        self._disk.restore(None, save_id)

    def pack(self, save_id: str, into) -> None:
        """把 workspace 和 skills 打成 tar 写进 into，复制一台时用。save_id 为空就是现在的样子。"""
        self.ready()
        docker_cli.run("exec", MOUNTER, "tar", "-C", self._disk.folder(save_id), "-cf", "-", "workspace", "skills",
                       timeout=120, save_to=into)
