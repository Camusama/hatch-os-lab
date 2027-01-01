"""哪一处的文件找谁要。

  home      你的文件            在 R2，常开，不碰任何机器
  sandbox   HatchOS VM 的       在 R2，机器睡着也能看和改
  microvm   E2B 的              在它的家目录里，要先叫醒机器
  cloud     Sprites 的          在那台机器自己的盘上，要先叫醒机器

四处的方法一样（integrations/r2/files_client.py 的 Area）；后两处没有自动的历史版本，要退回靠留底。
"""
from agent.compute import cells, providers
from integrations.machine_files import MachineFiles
from integrations.r2 import files_client
from integrations.r2.files_client import Area, FilesError

NAMES = (*files_client.AREAS, *providers.CLOUD)
OF_ENV = {"main": "sandbox", "microvm": "microvm", "cloud": "cloud"}   # 命令跑的环境 → 它的文件在哪一处


def on_machine(name: str) -> bool:
    """在机器上，要先叫醒它。"""
    return name in providers.CLOUD


def use(name: str) -> Area | MachineFiles:
    """拿到这一处，准备动它：在机器上的先叫醒。没有这一处、没配好、叫不醒都抛 FilesError。"""
    if name in files_client.AREAS:
        return files_client.AREAS[name]
    if name not in providers.CLOUD:
        raise FilesError(404, "没有这一处")
    why = providers.missing(name) or cells.wake_cloud(name)
    if why:
        raise FilesError(503, why)
    return providers.cloud(name).files("sandbox")
