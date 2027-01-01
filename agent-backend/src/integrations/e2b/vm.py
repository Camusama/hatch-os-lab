"""E2B：微型虚拟机，经官方 SDK 用。机器是消耗品，~ 才是本体：整个家目录是 R2 上的一块盘（integrations/home_disk.py）。

- 机器随时可以没有：闲置就停（E2B 的 pause），被删了、停太久了，下一条命令换一台新的，接上同一个 ~。
  装在 ~ 里的工具、登录文件、/workspace、/skills 都在；用 apt 装到系统里的跟着机器走，会没。
- 出网：和另外几端同一份白名单，再加 R2；由平台在机器外面执行。不放行任何 DNS 服务器，名字写在 /etc/hosts。
"""
import datetime as dt
import logging
import os
import shlex
import tempfile
import time

from integrations.heard import Cut
from integrations.home_disk import HomeDisk
from integrations.provider import new_save_id
from integrations.r2 import disk_client, files_client
from integrations.rented import EGRESS_ALLOW, RentedVM, guard, plain

_log = logging.getLogger(__name__)
TEMPLATE = "hatch-home"     # services/microvm/build_template.py 建的，挂载要用的工具已经装在里面
IDLE_S = 120                # 闲置多久停机：醒来只要半秒，不用久等
RETIRE_S = 4 * 3600         # 停了这么久就不再用它，换一台新的
HOME = "/home/user"
GUARD = guard(f"mountpoint -q {HOME}")
_MARK = "hatch-home"        # 凭机器上的这个标签认出自己的那台
_ALSO_NAMED = ("cdn-lfs.huggingface.co",)   # 通配的那条要写得出具体名字才解析得了
_ANY_IP = "1.1.1.1"         # 平台按名字转发，填哪个公网地址都行（E2B 文档「Resolving names with no DNS server」）


def _e2b():
    import e2b  # 没配 key 的部署不用装载它
    return e2b


def network(r2_host: str) -> dict:
    allow = [d.strip().lower() for d in os.environ.get("E2B_EGRESS_ALLOW", EGRESS_ALLOW).split(",") if d.strip()]
    return {"allow_out": [*allow, r2_host], "deny_out": ["0.0.0.0/0"], "dns_servers": []}


class E2BVM(RentedVM):
    """只有一台主机器，cell 名 "sandbox"。凭 metadata 认它，不记编号。"""

    name = "e2b"
    USER = "user"
    renewable = True
    FILES_WHERE = "R2 上的一块盘，挂成机器里的 ~"

    def __init__(self):
        super().__init__()
        self._label = os.environ.get("E2B_SANDBOX_LABEL", "main")
        self._main = ""
        self._used_at = 0.0   # 本副本上次用它是什么时候
        self._home = HomeDisk(disk_client.e2b_home, self._root, self._put, self.USER, HOME, before=self._before_mount)

    @staticmethod
    def _key() -> dict:
        return {"api_key": os.environ.get("E2B_API_KEY", "")}

    def missing(self) -> str:
        if not os.environ.get("E2B_API_KEY"):
            return "未配置：还没有填 E2B 的 API key"
        try:
            if not _e2b().Template.exists(TEMPLATE, request_timeout=5, **self._key()):
                return "未配置：沙箱模板还没有建"
        except _e2b().AuthenticationException:
            return "未配置：E2B 不认这个 API key"
        except Exception as exc:
            _log.warning("E2B 没查成：%s", type(exc).__name__)
            return "E2B 没有响应"
        try:
            disk_client.e2b_home.look()
        except files_client.FilesError:
            return "管它家目录的服务没有响应"
        return ""

    @staticmethod
    def r2_host() -> str:
        """机器连 R2 要放行的那个名字。"""
        return disk_client.e2b_home.look()["host"]

    # -- 机器 --
    def _found(self) -> list:
        """主机器，正常只有一台；最早的排前面。只看，不会叫醒。"""
        query = _e2b().SandboxQuery(metadata={_MARK: self._label})
        pages, out = _e2b().Sandbox.list(query=query, request_timeout=10, **self._key()), []
        while pages.has_next:
            out += pages.next_items()
        return sorted(out, key=lambda s: (s.started_at, s.sandbox_id))

    def state(self, cell: str) -> str:
        """running / sleeping / absent / unknown，给面板看。"""
        try:
            found = self._found()
        except Exception as exc:
            _log.warning("E2B 的状态没查到：%s", type(exc).__name__)
            return "unknown"
        return "absent" if not found else "running" if found[0].state.value == "running" else "sleeping"

    def is_up(self, cell: str) -> bool | None:
        return {"running": True, "sleeping": False}.get(self.state(cell))

    def probe(self, cell: str) -> dict:
        state = self.state(cell)
        return {"ok": True, "status": state} if state in ("running", "sleeping") else {"error": f"E2B 沙箱的状态是 {state}"}

    def _id(self, box) -> str:
        return box.sandbox_id

    def _open(self, cell: str, timeout: int):
        """连上主机器，睡着的会醒，没有就建。"""
        e2b = _e2b()
        timeout += IDLE_S
        if time.monotonic() - self._used_at > RETIRE_S or not self._used_at:
            self._retire_if_old()
        self._used_at = time.monotonic()
        if self._main:
            try:
                return e2b.Sandbox.connect(self._main, timeout=timeout, **self._key())
            except e2b.NotFoundException:   # 在外面被删了
                self._home.forget(self._main)
                self._main, self._replaced = "", True   # 上一台没了，这条要在新的一台里跑
        box = self._oldest_alive(timeout) or self._create(timeout)
        self._main = box.sandbox_id
        return box

    def _retire_if_old(self) -> None:
        """停了很久的那台不再叫醒来用：卸下家目录，删掉，下面会建新的。"""
        found = next(iter(self._found()), None)
        if found and found.state.value != "running" and dt.datetime.now(dt.timezone.utc) - found.end_at > dt.timedelta(seconds=RETIRE_S):
            _log.info("E2B 那台停了太久，换一台新的")
            self._discard(_e2b().Sandbox.connect(found.sandbox_id, timeout=IDLE_S, **self._key()))

    def _discard(self, box) -> None:
        self._home.detach(box, self._id(box))
        box.kill()
        self._forget(box)

    def renew(self, cell: str) -> None:
        """换一台新机器，接上同一个 ~。开着的程序会停。"""
        if self._found():
            self._discard(self._open(cell, 60))
        self.create(cell)

    def _oldest_alive(self, timeout: int, unless: str = ""):
        """名单里最早的、真的还在的那台，连上它。排到 unless 就不用再往后找。"""
        for found in self._found():
            if found.sandbox_id == unless:
                return None
            try:
                return _e2b().Sandbox.connect(found.sandbox_id, timeout=timeout, **self._key())
            except _e2b().NotFoundException:
                _log.info("名单里的 %s 已经删了，不用它", found.sandbox_id)   # 刚删掉的，名单里还会留一会儿
        return None

    def _create(self, timeout: int):
        made = _e2b().Sandbox.create(
            TEMPLATE, timeout=timeout, metadata={_MARK: self._label}, network=network(self.r2_host()),
            lifecycle={"on_timeout": "pause", "auto_resume": False}, **self._key())
        earlier = self._oldest_alive(timeout, unless=made.sandbox_id)
        if earlier:   # 别的副本同时也建了：都用最早那台
            made.kill()
        return earlier or made

    def _root(self, box, command: str, timeout: int = 90) -> str:
        try:
            return box.commands.run(command, user="root", cwd="/", timeout=timeout).stdout
        except _e2b().CommandExitException as exc:
            raise RuntimeError((exc.stderr or exc.stdout or f"exit {exc.exit_code}").strip()[-300:]) from None

    def _forget(self, box) -> None:
        super()._forget(box)
        self._home.forget(self._id(box))
        self._main = ""

    def _not_ready(self) -> None:
        super()._not_ready()
        self._home.forget()

    def _is_gone(self, sandbox_id: str) -> bool:
        """查实那台已经没了。问不到就抛，不许当成没了。"""
        try:
            _e2b().Sandbox.get_info(sandbox_id, **self._key())
            return False
        except _e2b().NotFoundException:
            return True

    def _make_ready(self, box) -> None:
        self._home.make_ready(box, self._id(box), self._is_gone)

    def _unsaved(self, box) -> str:
        return self._home.unsaved(box, self._id(box))

    def _fetch(self, box, path: str):
        whole = tempfile.TemporaryFile()
        for piece in box.files.read(path, format="stream", user=self.USER):
            whole.write(piece)
        whole.seek(0)
        return whole

    def _put(self, box, path: str, text: str) -> None:
        box.files.write(path, text, user="root")

    def _before_mount(self, box) -> None:
        names = [d for d in network(self.r2_host())["allow_out"] if "*" not in d] + list(_ALSO_NAMED)
        self._root(box, ": > /etc/resolv.conf && sed -i '/# hatch$/d' /etc/hosts && "
                        f"echo {shlex.quote(f'{_ANY_IP} ' + ' '.join(names) + ' # hatch')} >> /etc/hosts")

    def create(self, cell: str) -> dict:
        box = self._ready_box(cell, 0)
        return {"name": box.sandbox_id, "status": "running"}

    def start(self, cell: str) -> str | None:
        try:
            self.create(cell)
        except Exception as exc:
            return plain(exc)
        return None

    def stop(self, cell: str) -> str | None:
        """先把改动传完再停。内存和开着的程序留着，醒来接着跑。"""
        try:
            if self.state(cell) != "running":
                return None
            box = self._open(cell, 0)
            self._unsaved(box)
            box.pause(**self._key())
            quiet = 0
            for _ in range(20):   # 平台的名单晚一点才跟上，还会来回跳将近一秒；连着一秒多都说没在跑才算睡下，免得面板又跳回醒着
                quiet = 0 if self.state(cell) == "running" else quiet + 1
                if quiet == 5:
                    break
                time.sleep(0.25)
        except Exception as exc:
            return plain(exc)
        return None

    def destroy(self, cell: str) -> str | None:
        """删掉机器。~ 在 R2，不受影响。"""
        try:
            for found in self._found():
                _e2b().Sandbox.kill(found.sandbox_id, **self._key())
                self._home.forget(found.sandbox_id)
            self._main = ""
        except Exception as exc:
            return plain(exc)
        return None

    # -- 命令 --
    def _argv(self, box, cmd: str) -> list[str]:
        return ["bash", "-lc", cmd]

    def _talk(self, box, argv: list[str], timeout: int, hear) -> tuple[int, str]:
        err: list[str] = []
        try:
            code = box.commands.run(GUARD + shlex.join(argv), user="user", timeout=timeout, retain_output=False,
                                    on_stdout=hear, on_stderr=err.append).exit_code
        except _e2b().CommandExitException as exc:
            code = exc.exit_code
        except Exception as exc:
            raise Cut(plain(exc)) from exc
        return code, "".join(err)

    @staticmethod
    def _gone(box) -> bool:
        """机器是不是真没了。问不到的不算：可能只是网络抖了一下。"""
        try:
            return not box.is_running(request_timeout=5)
        except Exception as exc:
            _log.warning("没问到 E2B 那台机器还在不在：%s", type(exc).__name__)
            return False

    # -- 留底：~ 整个另存一份，在同一块盘里，只多记文件名和权限，不重传内容 --
    def files_apart(self, cell: str) -> bool:
        return True

    def checkpoint(self, cell: str, name: str = "") -> dict:
        save_id = new_save_id()
        self._home.save(self._ready_box(cell, 120), save_id, name)
        return {"id": save_id, "name": name}

    def list_checkpoints(self, cell: str) -> list[dict]:
        return self._home.saves(self._ready_box(cell, 30))

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        """用着 ~ 的程序会停。"""
        self._home.restore(self._ready_box(cell, 120), super().parse_checkpoint(checkpoint_id))
        return {"restored": checkpoint_id}

    # -- 复制：没有。~ 只有一块盘，同时只能挂在一台机器上 --
    def parse_checkpoint(self, raw: str) -> str:
        raise ValueError("E2B 这一端不能复制一台。")

    def owns_handle(self, handle: str) -> bool:
        return False
