"""E2B 机器的家目录：JuiceFS 挂 R2。干活的是机器里的 services/homedisk/home_disk.py，这里只管什么时候让它做什么。

机器只拿到一份临时凭证：只能碰这一块盘，24 小时作废，快到期就地换新的，不用重新挂。R2 的主密钥不进机器。
"""
import hashlib
import json
import shlex
import time
import uuid
from collections.abc import Callable

from integrations.r2.disk_client import DiskClient
from integrations.rented import SERVICES

HOME = "/home/user"
PUBLISH_S = 45          # 一条命令跑完，最多等多久把改动传完
_RENEW_S = 2 * 3600     # 凭证剩不到这么久就换一份
_LAB = "/opt/hatch"     # 和 home_disk.py 一致。设置和凭证在里面只有 root 读得到的地方
_TOOL = (SERVICES / "homedisk/home_disk.py").read_text()
_PATH = f"{_LAB}/home-disk-{hashlib.sha256(_TOOL.encode()).hexdigest()[:8]}.py"


class HomeDisk:
    def __init__(self, disk: DiskClient, root: Callable, put: Callable, before: Callable, user: str):
        """root / put：在那台机器里用 root 跑一句、写一个小文件。before(机器)：挂之前这家特有的准备。"""
        self.disk, self._root, self._put, self._before, self._user = disk, root, put, before, user
        self._good_until: dict[str, float] = {}   # 机器编号 → 凭证的到期时间

    def _do(self, box, action: str, timeout: int = 60) -> str:
        return self._root(box, f"python3 -I {_PATH} {action}", timeout)

    def _give(self, box, action: str, given: dict, timeout: int) -> None:
        """带凭证的内容从文件里读，不出现在命令行上，用完就删。"""
        letter = f"{_LAB}/given-{uuid.uuid4().hex[:8]}"
        self._root(box, f"install -m600 /dev/null {letter}")
        self._put(box, letter, json.dumps(given))
        self._do(box, f"{action} < {letter}; code=$?; rm {letter}; exit $code", timeout)

    def _status(self, box) -> dict | None:
        """机器里现在挂着哪一代。工具还不在就顺手放进去。"""
        said = self._root(box, f"[ ! -e {_PATH} ] || python3 -I {_PATH} status").strip()
        if said:
            return json.loads(said)
        self._root(box, f"install -d -m711 {_LAB}")
        self._put(box, _PATH, _TOOL)
        return json.loads(self._do(box, "status"))

    def make_ready(self, box, name: str, is_gone: Callable[[str], bool]) -> None:
        """挂着、凭证够用。name 是这台的编号；is_gone(别的机器) 查实它没了才许接过来。"""
        if self._good_until.get(name, 0) - time.time() > _RENEW_S:
            return
        have, known = self._status(box), self.disk.look()
        mine = known["machine"] == name and have and have["volume"] == known["volume"] and have["generation"] == known["generation"]
        if not mine:
            return self._attach(box, name, known["machine"], is_gone)
        until = have["expires_at"]
        if until - time.time() <= _RENEW_S:
            key = self.disk.renew(name)
            self._give(box, "renew", key, 60)
            until = key["expires_at"]
        if not have["fine"]:   # 挂载程序崩了就在原地重新挂，机器盘上的元数据和没传完的块都还在
            self._do(box, "up", 120)
        self._good_until[name] = until

    def _attach(self, box, name: str, holder: str, is_gone: Callable[[str], bool]) -> None:
        taken = holder not in ("", name)
        if taken and not is_gone(holder):
            raise RuntimeError("家目录还挂在另一台机器上，没有动它")
        given = self.disk.claim(name, force=taken)
        self._before(box)
        self._give(box, "attach", {**given, "mountpoint": HOME, "user": self._user}, 300)
        self.disk.attached(given["generation"])
        self._good_until[name] = given["expires_at"]

    def unsaved(self, box, name: str) -> str:
        """改动都到 R2 了是空串，否则说清楚。"""
        try:
            left = json.loads(self._do(box, f"publish {PUBLISH_S}", PUBLISH_S + 20))["left"]
        except Exception as exc:
            self.forget(name)   # 下次重新看
            return f"没能确认改动都存好了（{(str(exc).strip() or type(exc).__name__).splitlines()[-1][:200]}）"
        return f"还有 {left} 块没传完，机器开着时会接着传" if left else ""

    def forget(self, name: str = "") -> None:
        """不再当它挂着。不给编号就是全部。"""
        self._good_until = {k: v for k, v in self._good_until.items() if name and k != name}

    def detach(self, box, name: str) -> None:
        """传完、卸下来，这台就能删了。"""
        self.forget(name)
        if self._status(box):
            self._do(box, "detach", 300)

    # -- 留底：在盘里另存一份，只多记元数据 --
    def save(self, box, save_id: str, label: str) -> None:
        self._do(box, f"save {save_id} {shlex.quote(label)}", 120)

    def saves(self, box) -> list[dict]:
        return json.loads(self._do(box, "saves"))

    def restore(self, box, save_id: str) -> None:
        self._do(box, f"restore {save_id}", 120)
