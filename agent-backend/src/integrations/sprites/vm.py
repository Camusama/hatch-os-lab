"""Sprites：云端的一台整机，经官方 HTTP 接口用（sprites_client.py）。对照与实测见 docs/sprites-comparison.md。

- 主机器按名字取那一台，没有才建。文件、装过的软件都在它自己的盘上：平台保证这块盘持久，睡了醒了、换了宿主都在。
  盘和机器是一体的：机器被删了，盘也没了。这正是和 E2B 那一端（盘能拔下来换机器）对照的地方。
- 睡与醒归平台：闲置多久睡、睡时留什么，都用平台默认的；命令来了自动醒。这里没有计时、保活。
- 留底、恢复、复制都用平台的检查点：整块盘一起，软件和文件不分开。
- 命令：每条独立，从 /workspace 开始；时限由云端执行，到点真停掉。
- 出网：和本机出口门同一份白名单，由平台在机器外面执行。没核对过白名单的机器不跑命令。
"""
import base64
import logging
import os
import re
import tempfile
import time

from integrations.rented import EGRESS_ALLOW, RentedVM, guard
from integrations.sprites import shell
from integrations.sprites import sprites_client as api

_log = logging.getLogger(__name__)
_CHECK_S = 600             # 多久重新核对一次出网规则
GUARD = guard("[ -d /workspace ]")
# /workspace、/skills 就是 ~/workspace、~/skills，和 E2B 一样
_FOLDERS = ("for d in workspace skills; do [ -L /$d ] && continue; runuser -u sprite -- mkdir -p /home/sprite/$d; "
            "[ ! -d /$d ] || rmdir /$d; ln -s /home/sprite/$d /$d; done")
_UP = {"running": "running", "warm": "sleeping", "suspended": "sleeping", "cold": "sleeping"}


def egress_rules() -> list[dict]:
    names = os.environ.get("SPRITES_EGRESS_ALLOW", EGRESS_ALLOW).split(",")
    allow = [{"domain": d.strip().lower(), "action": "allow"} for d in names if d.strip()]
    return [*allow, {"domain": "*", "action": "deny"}]   # 空表也不等于放开


class SpritesVM(RentedVM):
    """cell 名："sandbox" 是主机器（SPRITES_MAIN_CELL），"sprite:<名>" 是复制出来的。"""

    name = "sprites"
    USER = "sprite"
    FILES_WHERE = "Sprites 那台机器自己的盘"

    def __init__(self):
        super().__init__()
        self._main = os.environ.get("SPRITES_MAIN_CELL", "hatch-sbx-main")
        self._ready: dict[str, float] = {}   # 机器名 → 上次核对完的时间

    def resolve(self, cell: str) -> str:
        return self._main if cell == "sandbox" else cell.removeprefix("sprite:")

    def missing(self) -> str:
        if not api.token():
            return "未配置：还没有填 Sprites 的访问令牌"
        try:
            self.info("sandbox", timeout=5)
        except api.SpritesError as exc:
            return "未配置：Sprites 不认这个访问令牌" if exc.status in (401, 403) else str(exc)
        except api.Unreachable:
            return "Sprites 没有响应"
        return ""   # 机器还没建也算配好：第一条命令会建

    # -- 机器 --
    def info(self, cell: str, timeout: float = 20) -> dict | None:
        """看一眼，不会叫醒它。没有这台是 None。"""
        try:
            found = api.call("GET", api.sprite(self.resolve(cell)), timeout=timeout)
            return None if (found or {}).get("status") == "deleting" else found   # 删除在后台收尾，要几秒
        except api.SpritesError as exc:
            if exc.status == 404:
                return None
            raise

    def state(self, cell: str) -> str:
        """running / sleeping / absent / unknown，给面板看。"""
        try:
            info = self.info(cell, timeout=5)
        except RuntimeError:
            return "unknown"
        return "absent" if info is None else _UP.get(info.get("status"), "unknown")

    def is_up(self, cell: str) -> bool | None:
        return {"running": True, "sleeping": False}.get(self.state(cell))

    def probe(self, cell: str) -> dict:
        """能不能用：睡着的也算，下一条命令会叫醒它。"""
        info = self.info(cell)
        if info is None:
            return {"error": f"Sprites 上没有 {self.resolve(cell)} 这台机器"}
        status = info.get("status")
        return {"ok": True, "status": status} if status in _UP else {"error": f"Sprites 机器状态是 {status}", "status": status}

    def create(self, cell: str) -> dict:
        """没有就建。先不开机：出网规则和花费上限设好了才第一次启动。半途失败就删掉，不留没上锁的机器。"""
        info = self.info(cell)
        if info is None:
            name = self.resolve(cell)
            try:
                api.call("POST", "/sprites", {
                    "name": name, "start": False,   # 网址默认就是私有的。标签、网址设置收窄的令牌都不许传
                    "config": {"max_cpus": int(os.environ.get("SPRITES_CPUS", "1")),
                               "max_ram_gb": float(os.environ.get("SPRITES_RAM_GB", "1"))}}, timeout=180)
            except api.SpritesError as exc:
                if exc.code != "already_exists":   # 别的副本刚建好：接着往下核对
                    raise
            else:
                try:
                    self._lock_down(cell)
                except Exception:
                    self.destroy(cell)
                    raise
            info = self.info(cell) or {}
        self._check(cell)
        return {"name": self.resolve(cell), "status": info.get("status")}

    def _allow(self, cell: str) -> None:
        api.call("POST", api.sprite(self.resolve(cell), "/policy/network"), {"rules": egress_rules()}, timeout=120)

    def _lock_down(self, cell: str) -> None:
        name = self.resolve(cell)
        self._allow(cell)
        cents = int(os.environ.get("SPRITES_SPEND_LIMIT_CENTS", "500"))
        if cents:   # 要整个组织的令牌才设得了；用收窄的令牌时填 0，到 Fly 后台去设
            api.call("PUT", api.sprite(name), {"spend_limit": {"amount_cents": cents}})

    def _check(self, cell: str) -> None:
        """跑命令之前：出网规则对得上，工作文件夹在。规则查不到就抛，不跑。"""
        name = self.resolve(cell)
        at = self._ready.get(name)
        if at is not None and time.monotonic() - at < _CHECK_S:
            return
        have = api.call("GET", api.sprite(name, "/policy/network")) or {}
        if not api.same_rules(have.get("rules"), egress_rules()):
            self._allow(cell)
        for wait in (1, 3, 0):   # 刚建好的机器偶尔先回 503。这一句重复跑没有副作用才重试，用户的命令不重试
            try:
                code, _, err = shell.ask(name, ["sh", "-c", _FOLDERS], "root", 30)
                break
            except api.SpritesError as exc:
                if exc.status != 503 or not wait:
                    raise
                time.sleep(wait)
        if code != 0:
            raise RuntimeError(f"Sprites 机器的工作文件夹没建成：{err[:200]}")
        self._ready[name] = time.monotonic()

    def start(self, cell: str) -> str | None:
        try:
            if self.info(cell) is None:
                self.create(cell)
            api.drain(api.stream("POST", api.sprite(self.resolve(cell), "/start"), {}, timeout=120), "sprite_resumed", "vm")
        except RuntimeError as exc:
            return None if getattr(exc, "code", "") == "already_running" else str(exc)
        return None

    def stop(self, cell: str) -> str | None:
        """让平台现在就睡，和它闲置时自己睡是同一种睡法。"""
        try:
            if self.state(cell) in ("absent", "sleeping"):
                return None
            api.drain(api.stream("POST", api.sprite(self.resolve(cell), "/suspend"), {}, timeout=120), "sprite_stopped")
        except RuntimeError as exc:
            return str(exc)
        return None

    def destroy(self, cell: str) -> str | None:
        """连它的盘一起没了。"""
        self._forget(self.resolve(cell))
        try:
            api.call("DELETE", api.sprite(self.resolve(cell)), timeout=60)
        except RuntimeError as exc:
            return None if getattr(exc, "status", 0) == 404 else str(exc)
        return None

    # -- 接上 rented.py 那一套：这一家的机器对象就是它的名字 --
    def _open(self, cell: str, timeout: int) -> str:
        """核对过出网规则的主机器。睡着的不用叫，下一个请求会叫醒它。"""
        try:
            self._check(cell)
        except api.SpritesError as exc:
            if exc.status != 404 or cell != "sandbox":
                raise
            self._replaced = self.resolve(cell) in self._has_tools   # 刚才还在用的那台没了
            self._forget(self.resolve(cell))
            self.create(cell)   # 主机器第一次用时才建；复制出来的没了就是没了
        return self.resolve(cell)

    def _id(self, box: str) -> str:
        return box

    def _root(self, box: str, command: str, timeout: int = 90) -> str:
        try:
            return shell.must(box, ["sh", "-c", command], user="root", timeout=timeout)
        except api.SpritesError as exc:
            if exc.status == 404:   # 机器在外面被删了：下次重新核对
                self._ready.pop(box, None)
            raise

    def _put(self, box: str, path: str, text: str) -> None:
        draft = "/tmp/hatch-" + os.urandom(6).hex()   # 文件接口写不进 /run 这类另挂的目录，先放在盘上再搬
        shell.put(box, draft, text.encode())
        self._root(box, f"mv {draft} {path} && chmod 600 {path}")

    def _make_ready(self, box: str) -> None:
        """盘是它自己的，不用挂；文件夹在 _check 里核对过。"""

    def _unsaved(self, box: str) -> str:
        return ""   # 写进盘里就算数，持久归平台管

    def _fetch(self, box: str, path: str):
        """平台的接口只能写文件，读要自己搬：编成文字从输出里拿。"""
        whole, half = tempfile.TemporaryFile(), ""

        def take(text: str) -> None:
            nonlocal half
            half += text
            ready = len(half) // 4 * 4
            whole.write(base64.b64decode(half[:ready]))
            half = half[ready:]
        self._ask(box, ["base64", "-w0", path], 300, take)
        whole.seek(0)
        return whole

    def _gone(self, box: str) -> bool:
        try:
            return self.info(box, timeout=5) is None
        except RuntimeError as exc:
            _log.warning("没问到 Sprites 那台机器还在不在：%s", exc)
            return False

    def _argv(self, box: str, cmd: str) -> list[str]:
        return shell.bash(box, cmd)

    def _talk(self, box: str, argv: list[str], timeout: int, hear) -> tuple[int, str]:
        return shell.talk(box, ["sh", "-c", GUARD + '"$@"', "hatch", *argv], timeout, hear)

    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15,
             run_id: str = "", tell=None) -> dict:
        try:
            return super().exec(cell, cmd, session, timeout, run_id, tell)
        except api.SpritesError as exc:
            if exc.status != 404 or cell != "sandbox":
                raise
            self._forget(self.resolve(cell))   # 机器在外面被删了，命令没跑过：另建一台再来
            return super().exec(cell, cmd, session, timeout, run_id, tell)

    def _forget(self, box: str) -> None:
        super()._forget(box)
        self._ready.pop(box, None)

    def _not_ready(self) -> None:
        super()._not_ready()
        self._ready.clear()

    # -- 留底与恢复：整块盘 --
    _CHECKPOINT = re.compile(r"v?[0-9A-Za-z_-]{1,40}")

    def checkpoint(self, cell: str, name: str = "") -> dict:
        return {"id": api.checkpoint(self._open(cell, 180), name), "name": name}

    def list_checkpoints(self, cell: str) -> list[dict]:
        rows = api.call("GET", api.sprite(self.resolve(cell), "/checkpoints")) or []
        return [{"id": c["id"], "name": c.get("comment") or "", "created_at": c.get("create_time") or c.get("created_at")} for c in rows]

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        name, checkpoint_id = self.resolve(cell), super().parse_checkpoint(checkpoint_id)
        err = None if self.is_up(cell) else self.start(cell)   # 平台不给睡着的机器恢复
        if err:
            raise RuntimeError(err)
        api.drain(api.stream("POST", api.sprite(name, "/restore"), {"id": checkpoint_id}, timeout=300), "restore")
        self._forget(name)
        return {"restored": checkpoint_id}

    # -- 复制 --
    def fork_handle(self, fork_id: str) -> str:
        return "sprite:hatch-sandbox-" + fork_id.removeprefix("fork-")

    def owns_handle(self, handle: str) -> bool:
        return handle.startswith("sprite:")

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        """平台只能从检查点复制：没指定就先给现在的样子留一个底。出网规则会跟过去，再收紧一次；花费上限要重新设。"""
        kept = self.parse_checkpoint(from_checkpoint) or self.checkpoint(cell, "复制前自动留底")["id"]
        api.drain(api.stream("POST", api.sprite(self.resolve(cell), "/fork"), {"id": kept, "new_sprite_name": self.resolve(handle)},
                             timeout=300), "fork")
        self._lock_down(handle)
        return handle

    def destroy_fork(self, handle: str) -> None:
        err = self.destroy(handle)
        if err:
            raise RuntimeError(err)
