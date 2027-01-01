"""哪一处的文件找谁要。

  home      你的文件            在 R2，常开，不碰任何机器；动手之前自动记一版，能退回
  microvm   E2B 的              都在各自的家目录里，要先叫醒机器；没有自动的历史版本，要退回靠留底
  cloud     Sprites 的
  hatch_cloud   装在 Sprites 里那套 HatchOS 的
  sandbox   HatchOS VM 的

几处的方法一样（integrations/r2/files_client.py 的 Area）。
"""
from agent.compute import cells, providers
from integrations.machine_files import MachineFiles
from integrations.r2 import files_client
from integrations.r2.files_client import Area, FilesError

HOME = "home"
OF_ENV = {"main": "sandbox", "microvm": "microvm", "cloud": "cloud", "hatch_cloud": "hatch_cloud"}   # 命令跑的环境 → 它的文件在哪一处
_ENV_OF = {area: env for env, area in OF_ENV.items()}
NAMES = (HOME, *_ENV_OF)


def use(name: str) -> Area | MachineFiles:
    """拿到这一处，准备动它：在机器上的先叫醒。没有这一处、没配好、叫不醒都抛 FilesError。"""
    if name == HOME:
        return files_client.home
    if name not in _ENV_OF:
        raise FilesError(404, "没有这一处")
    try:
        provider, cell = providers.machine_of(_ENV_OF[name])
    except RuntimeError as exc:
        raise FilesError(503, str(exc)) from exc
    why = cells.ensure_awake(cells.VM) if _ENV_OF[name] == "main" else cells.wake_cloud(name)
    if why:
        raise FilesError(503, why)
    return provider.files(cell)
