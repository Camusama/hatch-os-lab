"""一台机器上挂着的那份 R2 目录：跑命令之前看得到外面的改动，跑完等改动都传上去。

E2B 和 HatchOS VM 用的是同一个挂载工具（services/r2mount/hatch_fs.py），差别只在怎么到那台机器上跑它：
由 provider 给 run(子命令, 最多等几秒) → 输出。
"""
import json
import time
from collections.abc import Callable

from integrations.r2.files_client import MountedArea

FLUSH_S = 45   # 跑完最多等多久把改动传完
Run = Callable[[str, int], str]


class R2Mount:
    def __init__(self, area: MountedArea):
        self.area = area
        self._listed_at = 0.0   # 机器那边的目录列表至少新到什么时候（本机的单调钟）

    def good_until(self, run: Run) -> int:
        """挂载凭证什么时候到期，没挂着是 0。"""
        return int(run("ready", 30))

    def see_outside_changes(self, run: Run) -> None:
        asked = time.monotonic()
        if asked - self.area.changed_ago() >= self._listed_at:
            run("refresh", 60)
            self._listed_at = asked

    def flush(self, run: Run) -> str:
        """等到改动都进了 R2。都进了是空串，否则说还差几个。"""
        left = json.loads(run(f"flush {FLUSH_S}", FLUSH_S + 20))
        n = left["left"] + left["failed"]
        return f"还有 {n} 个文件没传完，机器开着时会接着传" if n else ""
