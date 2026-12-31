"""家目录卷：根目录、唯一的一把锁、路径检查，以及盘挂上没有。"""
import os

from files import Files

ROOT = "/export/home"


def home_mounted() -> bool:
    return os.path.ismount(ROOT)


HOME = Files(ROOT, lambda: home_mounted())
# 家目录与暂存队列的唯一一把锁：applier 落盘、收写、读、打包、恢复都拿着它做。
# 恢复期间到达的 /write 因此排在恢复之后入队，按新内容落盘。
HOME_LOCK = HOME.lock
require_mounted = HOME.require_mounted
VM_HEARTBEAT = ".vm-alive"   # 2026-12-29 前计算 VM 的心跳文件，现在没人写了；旧存档里还有，打包和恢复都跳过它
