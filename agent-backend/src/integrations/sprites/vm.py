"""Sprites：云端的一台整机，经官方 HTTP 接口用（sprites_client.py）。对照与实测见 docs/sprites-comparison.md。

- 主机器按名字取那一台，没有才建。装过的软件在它自己的盘上；/workspace 在 R2，和 E2B 同一套（rented.py）。
- 睡与醒归平台：闲置多久睡、睡时留什么，都用平台默认的；命令来了自动醒。这里没有计时、保活。
- 留底：文件在 R2 留一版，软件用平台的检查点，两份用同一个编号对上；恢复时一起退。
- 复制：从检查点另开一台，文件抄一份放在它自己盘上，不挂 R2。
- 命令：每条独立，从 /workspace 开始；时限由云端执行，到点真停掉。
- 出网：和本机出口门同一份白名单，主机器再加 R2，由平台在机器外面执行。没核对过白名单的机器不跑命令。
"""
import logging
import os
import time

from integrations.provider import new_run_id
from integrations.rented import EGRESS_ALLOW, GUARD, RentedVM
from integrations.sprites import shell
from integrations.sprites import sprites_client as api

_log = logging.getLogger(__name__)
_CHECK_S = 600             # 多久重新核对一次出网规则
# 挂载要用的工具，机器里没有才装一次，留在它的盘上。装的时候临时放行这几个下载源，装完收回
_TOOLS_FROM = ("archive.ubuntu.com", "security.ubuntu.com", "downloads.rclone.org")
_RCLONE = "rclone-v1.76.1-linux-amd64"   # 和 services/r2mount/Dockerfile、services/microvm/build_template.py 同一版
_RCLONE_SHA256 = "76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31"
_HAS_TOOLS = "command -v rclone && command -v fusermount3 && command -v fuser"
_INSTALL = ("set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q; "
            "apt-get install -yq --no-install-recommends fuse3 psmisc; cd /tmp; "
            f"curl -fsSL --retry 3 -o rclone.zip https://downloads.rclone.org/v1.76.1/{_RCLONE}.zip; "
            f"echo '{_RCLONE_SHA256}  rclone.zip' | sha256sum -c --status; "
            f"unzip -qjo rclone.zip {_RCLONE}/rclone -d /usr/local/bin; rm rclone.zip")
_FRESH = "rm -rf /run/hatch /var/cache/hatch"   # 盘是从检查点来的：上面的凭证和没传完的缓存都是旧的，不能用
_PAIRED = "hatch:"   # 平台检查点的备注以它开头，后面是文件那一份的编号
_UP = {"running": "running", "warm": "sleeping", "suspended": "sleeping", "cold": "sleeping"}


def egress_rules(*more: str) -> list[dict]:
    names = [*os.environ.get("SPRITES_EGRESS_ALLOW", EGRESS_ALLOW).split(","), *more]
    allow = [{"domain": d.strip().lower(), "action": "allow"} for d in names if d.strip()]
    return [*allow, {"domain": "*", "action": "deny"}]   # 空表也不等于放开


class SpritesVM(RentedVM):
    """cell 名："sandbox" 是主机器（SPRITES_MAIN_CELL），"sprite:<名>" 是复制出来的。"""

    name = "sprites"
    AREA = "cloud"
    USER = "sprite"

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
        return self.files_missing()   # 机器还没建也算配好：第一条命令会建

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

    def _rules(self, cell: str, *more: str) -> list[dict]:
        return egress_rules(*((self.r2_host(),) if self.files_apart(cell) else ()), *more)

    def _allow(self, cell: str, *more: str) -> None:
        api.call("POST", api.sprite(self.resolve(cell), "/policy/network"), {"rules": self._rules(cell, *more)}, timeout=120)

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
        if not api.same_rules(have.get("rules"), self._rules(cell)):
            self._allow(cell)
        for wait in (1, 3, 0):   # 刚建好的机器偶尔先回 503。这一句重复跑没有副作用才重试，用户的命令不重试
            try:
                code, _, err = shell.ask(name, ["sh", "-c", f"mountpoint -q {shell.WORKDIR} || {{ mkdir -p {shell.WORKDIR} && chown sprite {shell.WORKDIR}; }}"], "root", 30)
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
        """先把改动传完，再让平台现在就睡，和它闲置时自己睡是同一种睡法。"""
        try:
            if self.state(cell) in ("absent", "sleeping"):
                return None
            if self.files_apart(cell):
                self._settle(self.resolve(cell))
            api.drain(api.stream("POST", api.sprite(self.resolve(cell), "/suspend"), {}, timeout=120), "sprite_stopped")
        except RuntimeError as exc:
            return str(exc)
        return None

    def destroy(self, cell: str) -> str | None:
        self._ready.pop(self.resolve(cell), None)
        self._can_run.discard(self.resolve(cell))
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
            self._replaced = self.resolve(cell) in self._good_until   # 刚才还在用的那台没了
            self._good_until.pop(self.resolve(cell), None)
            self._can_run.discard(self.resolve(cell))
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

    def _before_mount(self, box: str) -> None:
        if shell.ask(box, ["sh", "-c", _HAS_TOOLS], "root", 30)[0] == 0:
            return
        self._allow("sandbox", *_TOOLS_FROM)
        try:
            self._root(box, _INSTALL, 240)
        finally:
            self._allow("sandbox")

    def _gone(self, box: str) -> bool:
        try:
            return self.info(box, timeout=5) is None
        except RuntimeError as exc:
            _log.warning("没问到 Sprites 那台机器还在不在：%s", exc)
            return False

    def _argv(self, box: str, cmd: str) -> list[str]:
        return shell.bash(box, cmd)

    def _talk(self, box: str, argv: list[str], timeout: int, hear) -> tuple[int, str]:
        """主机器的 /workspace 要挂着才跑；复制出来的在自己盘上，进去就行。"""
        go = GUARD if box == self._main else f"cd {shell.WORKDIR} && exec "
        return shell.talk(box, ["sh", "-c", go + '"$@"', "hatch", *argv], timeout, hear)

    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15,
             run_id: str = "", tell=None) -> dict:
        run_id = run_id or new_run_id()
        if not self.files_apart(cell):   # 复制出来的：没有要挂、要传的文件，没了就是没了
            return self._command(self._open(cell, timeout), cmd, timeout, run_id, tell)
        try:
            return super().exec(cell, cmd, session, timeout, run_id, tell)
        except api.SpritesError as exc:
            if exc.status != 404:
                raise
            self._ready.pop(self.resolve(cell), None)   # 机器在外面被删了，命令没跑过：另建一台再来
            return super().exec(cell, cmd, session, timeout, run_id, tell)

    def _forget(self, box: str) -> None:
        super()._forget(box)
        self._ready.pop(box, None)

    # -- 复制出来的那几台：文件和技能在它自己盘上 --
    def skills(self, cell: str) -> list[dict]:
        if self.files_apart(cell):
            return super().skills(cell)
        listed = shell.must(self.resolve(cell), ["sh", "-c", f'mkdir -p ~/{self.SKILLS_DIR} && cd ~/{self.SKILLS_DIR} && '
                                                 'for f in *; do [ -f "$f" ] && echo "$(wc -c < "$f") $f"; done; true'])
        return [{"name": name, "bytes": int(size)} for size, name in (line.split(None, 1) for line in listed.splitlines())]

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        if self.files_apart(cell):
            return super().save_skill(cell, name, content)
        self._check_skill_name(name)
        shell.write_as_user(self.resolve(cell), f"~/{self.SKILLS_DIR}/{name}", content.encode())
        return {"saved": name}

    # -- 留底与恢复 --
    def _paired(self, name: str, checkpoint_id: str) -> str:
        """和文件那一份配对的平台检查点，没有是空串。"""
        rows = api.call("GET", api.sprite(name, "/checkpoints")) or []
        return next((c["id"] for c in rows if (c.get("comment") or "").split(" ")[0] == _PAIRED + checkpoint_id), "")

    def checkpoint(self, cell: str, name: str = "") -> dict:
        box = self._open(cell, 180)
        self._settle(box)
        made = self.area.checkpoint(name)
        api.checkpoint(box, f"{_PAIRED}{made['id']} {name}")
        return made

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        """文件退回那一版；那时一起留了软件的，整台也退回去。"""
        self.release_files(cell)
        name = self.resolve(cell)
        machine = self._paired(name, checkpoint_id) if self.info(cell) else ""
        if machine:
            api.drain(api.stream("POST", api.sprite(name, "/restore"), {"id": machine}, timeout=300), "restore")
            self._ready.pop(name, None)
            self._can_run.discard(name)
            self._root(name, _FRESH)
        return self.area.restore_checkpoint(checkpoint_id)

    # -- 复制 --
    def fork_handle(self, fork_id: str) -> str:
        return "sprite:hatch-sandbox-" + fork_id.removeprefix("fork-")

    def owns_handle(self, handle: str) -> bool:
        return handle.startswith("sprite:")

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        """平台只能从检查点复制：没指定就先给现在的样子留一个底。出网规则会跟过去，再收紧一次；花费上限要重新设。"""
        files = self.parse_checkpoint(from_checkpoint) or self.checkpoint(cell, "复制前自动留底")["id"]
        source, name = self.resolve(cell), self.resolve(handle)
        machine = self._paired(source, files) or api.checkpoint(source, "复制用")
        api.drain(api.stream("POST", api.sprite(source, "/fork"), {"id": machine, "new_sprite_name": name}, timeout=300), "fork")
        self._lock_down(handle)
        shell.put(name, "/tmp/files.tar.gz", self.area.checkpoint_archive(files))
        self._root(name, f"{_FRESH}; rm -rf {shell.WORKDIR} && mkdir -p {shell.WORKDIR} && tar -xzf /tmp/files.tar.gz -C {shell.WORKDIR} && "
                         f"chown -R sprite: {shell.WORKDIR} && rm /tmp/files.tar.gz", 240)
        return handle

    def destroy_fork(self, handle: str) -> None:
        err = self.destroy(handle)
        if err:
            raise RuntimeError(err)
