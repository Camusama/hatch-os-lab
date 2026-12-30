"""家目录卷：根目录、唯一的一把锁、路径检查，以及盘挂上没有。"""
import os
import threading
from pathlib import Path

ROOT = Path("/export/home")
# 家目录与暂存队列的唯一一把锁：applier 落盘、收写、读、打包、恢复都拿着它做。
# 恢复期间到达的 /write 因此排在恢复之后入队，按新内容落盘。
HOME_LOCK = threading.Lock()
VM_HEARTBEAT = ".vm-alive"   # 2026-12-29 前计算 VM 的心跳文件，现在没人写了；旧存档里还有，打包和恢复都跳过它


class Refused(Exception):
    """现在不能做，code 与 obj 就是要回给调用方的响应。"""

    def __init__(self, code, obj):
        super().__init__(obj["error"])
        self.code, self.obj = code, obj


def safe_path(rel: str) -> Path | None:
    """家目录里的相对路径 → 绝对路径；跑到根目录外面的返回 None。"""
    path = (ROOT / rel).resolve()
    return path if path == ROOT or ROOT in path.parents else None


def home_mounted() -> bool:
    return os.path.ismount(ROOT)


def require_mounted():
    """/export/home 卸载后（优雅停机途中）只剩一个空目录：
    打包会得到一份空快照，恢复会写进容器层。"""
    if not home_mounted():
        raise Refused(503, {"error": "home volume is not mounted"})
