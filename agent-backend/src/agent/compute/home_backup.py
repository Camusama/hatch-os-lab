"""HatchOS VM 的家目录 ~ 什么时候备份：虚拟机醒着、没有活在跑、离上次满一天，就存一份。

只由协调器来问，不为了备份叫醒虚拟机。怎么打包见 integrations/hatchos/vm_home.py；手动备份、恢复用 tools/home_backup.py。
"""
import logging
import threading
import time

from agent.compute import cells, machine
from integrations.hatchos import edge_client, platform_client, vm_home
from integrations.r2 import files_client

_log = logging.getLogger(__name__)
EVERY_S = 24 * 3600
RETRY_S = 3600        # 没存成，隔这么久再试
_next_at = 0.0        # 几点之后再看。没变化的不另存，所以不能只看最近那份是哪天的
_working: threading.Thread | None = None


def start_if_due() -> bool:
    """该备份就在后台开始。返回是不是正在备份：这时别让整台睡下。"""
    global _working
    if _working and _working.is_alive():
        return True
    if time.time() < _next_at or not platform_client.guards(edge_client.url()) or machine.busy():
        return False
    _working = threading.Thread(target=_back_up, daemon=True, name="home-backup")
    _working.start()
    return True


def _back_up() -> None:
    global _next_at
    try:
        last = next(iter(files_client.sandbox.home_backups()), None)
        wait = last["created_at"] + EVERY_S - time.time() if last else 0
        if wait <= 0:
            saved = vm_home.back_up()
            _log.warning("HatchOS VM 的家目录：%s", f"已备份到 R2，{saved['size_bytes']} 字节" if saved else "没有变化，不用另存")
            wait = EVERY_S
        _next_at = time.time() + wait
    except Exception as exc:
        _next_at = time.time() + RETRY_S
        _log.warning("HatchOS VM 的家目录没有备份成，%d 分钟后再试：%s", RETRY_S // 60, exc)


def restore(backup_id: str) -> None:
    """换之前先让沙箱睡下，换完之前谁也叫不醒它。"""
    with cells.held_asleep(cells.VM):
        vm_home.restore(backup_id)


def said() -> str:
    """给说明里用的一句话：最近一次备份是什么时候。"""
    try:
        kept = files_client.sandbox.home_backups()
    except files_client.FilesError as exc:
        _log.warning("家目录的备份查不到：%s", exc)
        return "最近一次备份的时间暂时查不到。"
    if not kept:
        return "还没有备份过。"
    return time.strftime("最近存下的一份是 %Y-%m-%d %H:%M", time.localtime(kept[0]["created_at"])) + f"，现在留着 {len(kept)} 份。"
