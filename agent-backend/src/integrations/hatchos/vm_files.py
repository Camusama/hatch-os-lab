"""主沙箱的工作文件夹和技能库：在 R2，由 hatch-files 容器挂成普通文件夹（services/r2mount），沙箱启动时接过去。

挂载用的是 7 天的临时凭证，沙箱拿不到；快到期就在沙箱停着的时候换。挂载的容器一重启，沙箱手里的就作废了，要跟着重启。"""
import json
import logging
import threading
import time

from integrations.hatchos import docker_cli
from integrations.r2 import files_client
from integrations.r2.r2_mount import R2Mount

_log = logging.getLogger(__name__)
MOUNTER = "hatch-files"      # 挂 R2 的那个容器
RENEW_ASLEEP_S = 24 * 3600   # 沙箱停着时，凭证剩不到这么久就换
RENEW_AWAKE_S = 3600         # 沙箱开着时换要重启它，能拖就拖


class MountedFiles:
    def __init__(self, wait_answering):
        """wait_answering：重启沙箱之后，等到它又能接命令。"""
        self._wait_answering = wait_answering
        self._mount = R2Mount(files_client.sandbox)
        self._mounted: tuple[str, float] = ("", 0)   # 挂载的容器哪次启动的，那次的凭证什么时候到期
        self._lock = threading.Lock()

    @staticmethod
    def _tool(command: str, timeout: int) -> str:
        return docker_cli.run("exec", MOUNTER, "python3", "/app/keeper.py", *command.split(), timeout=timeout)

    def _look_at_files(self) -> tuple[bool, float]:
        """(沙箱手里那份挂载是不是现在这份, 凭证还能用几秒)。挂载的容器重启过，沙箱手里的就作废了，要跟着重启。"""
        try:
            files, box = json.loads(docker_cli.run("inspect", "-f", "json", MOUNTER, "hatch-sandbox", timeout=15))
            since = files["State"]["StartedAt"]
            if not files["State"]["Running"]:
                return False, 0
            if self._mounted[0] != since:
                until = self._mount.good_until(self._tool)
                self._mounted = since if until else "", until   # 还没挂好的不记，下次再问
            return since < box["State"]["StartedAt"], self._mounted[1] - time.time()
        except (RuntimeError, ValueError) as exc:
            _log.warning("没问到文件挂得怎么样：%s", exc)
            return False, 0

    def _mount_again(self) -> None:
        """换一份凭证重新挂。沙箱手里那份跟着作废，所以要在它停着时做，或做完重启它。"""
        docker_cli.run("restart", "-t", "75", MOUNTER, timeout=100)
        self._mounted, deadline = ("", 0), time.monotonic() + 40
        while self._look_at_files()[1] <= RENEW_ASLEEP_S:
            if time.monotonic() > deadline:
                raise RuntimeError("文件没有挂上，R2 可能连不上")
            time.sleep(0.5)

    def ready_for(self, sandbox_up: bool) -> None:
        with self._lock:
            same, left_s = self._look_at_files()
            renew = left_s <= (RENEW_AWAKE_S if sandbox_up else RENEW_ASLEEP_S)
            if renew:
                self._mount_again()
            if sandbox_up and (renew or not same):
                docker_cli.run("compose", "restart", "sandbox")
                self._wait_answering()

    def _see_files(self) -> None:
        for last in (False, True):
            self.ready_for(sandbox_up=True)
            try:
                return self._mount.see_outside_changes(self._tool)
            except RuntimeError as exc:   # 挂载程序刚死：重新问一遍，不好就换一份挂载
                if last:
                    raise
                _log.warning("挂载没有应答，重新看一遍：%s", exc)
                self._mounted = "", 0

    def around(self, run) -> dict:
        """跑之前看得到外面的改动，跑完等改动都进了 R2。"""
        try:
            self._see_files()
        except (RuntimeError, ValueError) as exc:
            return {"error": f"没有执行：{str(exc)[:300]}"}
        result = run()
        try:
            unsaved = self._mount.flush(self._tool)
        except (RuntimeError, ValueError) as exc:
            unsaved = f"没能确认改动都存好了（{str(exc)[:200]}）"
        return {**result, "error": "；".join(p for p in (result.get("error"), unsaved) if p)} if unsaved else result
