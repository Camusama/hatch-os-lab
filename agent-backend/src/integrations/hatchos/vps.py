"""HatchOS VM 那一套装在一台远端 VPS 上（docs/vps-deploy.md）。"""
import os

from integrations.hatchos import docker_cli
from integrations.hatchos.vm import HatchOSVM


class _OwnDisk:
    """那边的文件在它自己的盘上，没有挂 R2：没有要准备的，跑完也没有要传的。"""

    def ready_for(self, sandbox_up: bool) -> None:
        pass

    def around(self, run) -> dict:
        return run()


class VpsVM(HatchOSVM):
    """同一套自研栈，部署在远端 VPS 上（deploy/vps/hatch-vps.sh）。
    机器动作与 HatchOSVM 完全相同，差别只有 docker/compose 指向哪里：
    DOCKER_HOST 是隧道转发过来的 socket，compose 定义取部署时那份 stack.env。
    端点（EDGE_URL、HOME_API_URL、SANDBOX_FILES_URL、LOGINAGENT_URL、DATABASE_URL）沿用既有变量，
    由 `hatch-vps.sh consume on` 一并写好。

    缺配置就拒绝启动，绝不回落到本机默认值：半套指 VPS、半套指本机时，
    停机和建 fork 会落到生产栈上。"""

    name = "vps"

    def __init__(self):
        host = os.environ.get("DOCKER_HOST", "")
        stack_env = os.environ.get("VPS_STACK_ENV", "")
        if not host or host == docker_cli.DEFAULT_HOST:
            raise RuntimeError("VM_BACKEND=vps 但 DOCKER_HOST 没指向 VPS；"
                               "用 deploy/vps/hatch-vps.sh consume <目标> on 配置")
        if not os.path.isfile(stack_env):
            raise RuntimeError("VM_BACKEND=vps 但 VPS_STACK_ENV 不是有效文件")
        missing = [k for k in ("EDGE_URL", "HOME_API_URL", "SANDBOX_FILES_URL", "LOGINAGENT_URL",
                               "DATABASE_URL") if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"VM_BACKEND=vps 缺配置：{', '.join(missing)}")
        super().__init__()
        self._files = _OwnDisk()
