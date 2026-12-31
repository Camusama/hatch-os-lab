"""E2B provider：微型虚拟机，经官方 SDK 用。文件在 R2，挂载、留底都在 vm_rented.py，这里只有 E2B 特有的。

- 机器随时可以没有：闲置就停（E2B 的 pause），被删了下一条命令再建一台。装过的包跟着机器走，会没；文件不会。
- 出网：和另外几端同一份白名单，再加 R2；由平台在机器外面执行。不放行任何 DNS 服务器，名字写在 /etc/hosts。
"""
import logging
import os
import shlex
import time

from agent.compute.vm_rented import EGRESS_ALLOW, GUARD, RentedProvider, plain

_log = logging.getLogger(__name__)
TEMPLATE = "hatch-sandbox"  # services/microvm/build_template.py 建的，挂载要用的工具已经装在里面
_SHELL = GUARD + "timeout -k 2 \"$1\" bash -lc \"$2\""   # 到时限真停掉
IDLE_S = 120                # 闲置多久停机：醒来只要半秒，不用久等
_SLACK_S = 15               # 让机器里先报超时
MAX_OUTPUT = 8000           # 每路最多给回多少字，与另外几端一致
_KEEP = 256 * 1024
_ALSO_NAMED = ("cdn-lfs.huggingface.co",)   # 通配的那条要写得出具体名字才解析得了
_ANY_IP = "1.1.1.1"         # 平台按名字转发，填哪个公网地址都行（E2B 文档「Resolving names with no DNS server」）


def _e2b():
    import e2b   # 没配 key 的部署不用装载它
    return e2b


def network(r2_host: str) -> dict:
    allow = [d.strip().lower() for d in os.environ.get("E2B_EGRESS_ALLOW", EGRESS_ALLOW).split(",") if d.strip()]
    return {"allow_out": [*allow, r2_host], "deny_out": ["0.0.0.0/0"], "dns_servers": []}


class _Kept:
    """收一路输出，最多留 _KEEP 个字。"""

    def __init__(self):
        self.text, self.full = "", False

    def add(self, part: str) -> None:
        room = _KEEP - len(self.text)
        self.full = self.full or len(part) > room
        self.text += part[:max(room, 0)]


class MicrovmProvider(RentedProvider):
    """只有一台主机器，cell 名 "sandbox"。凭 metadata 认它，不记编号。"""

    name = "e2b"
    AREA = "microvm"
    USER = "user"

    def __init__(self):
        super().__init__()
        self._label = os.environ.get("E2B_SANDBOX_LABEL", "main")
        self._main = ""

    def manages(self, cell: str) -> bool:
        return cell == "sandbox"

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
        return self.files_missing()

    # -- 机器 --
    def _found(self) -> list:
        """主机器，正常只有一台；最早的排前面。只看，不会叫醒。"""
        query = _e2b().SandboxQuery(metadata={"hatch": self._label})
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
        timeout += _SLACK_S + IDLE_S
        if self._main:
            try:
                return e2b.Sandbox.connect(self._main, timeout=timeout, **self._key())
            except e2b.NotFoundException:   # 在外面被删了
                self._good_until.pop(self._main, None)
                self._main, self._replaced = "", True   # 上一台没了，这条要在新的一台里跑
        box = self._oldest_alive(timeout) or self._create(timeout)
        self._main = box.sandbox_id
        return box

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
            TEMPLATE, timeout=timeout, metadata={"hatch": self._label}, network=network(self.r2_host()),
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
        self._main = ""

    def _put(self, box, path: str, text: str) -> None:
        box.files.write(path, text, user="root")

    def _before_mount(self, box) -> None:
        names = [d for d in network(self.r2_host())["allow_out"] if "*" not in d] + list(_ALSO_NAMED)
        self._root(box, ": > /etc/resolv.conf && sed -i '/# hatch$/d' /etc/hosts && "
                        f"echo {shlex.quote(f'{_ANY_IP} ' + ' '.join(names) + ' # hatch')} >> /etc/hosts")

    def create(self, cell: str) -> dict:
        box = self._open(cell, 0)
        self._make_ready(box)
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
            self._settle(box)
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
        """删掉机器。文件在 R2，不受影响。"""
        try:
            for found in self._found():
                _e2b().Sandbox.kill(found.sandbox_id, **self._key())
                self._good_until.pop(found.sandbox_id, None)
            self._main = ""
        except Exception as exc:
            return plain(exc)
        return None

    def list_cells(self) -> list[str]:
        return [s.sandbox_id for s in self._found()]

    # -- 命令 --
    def _command(self, box, cmd: str, timeout: int) -> dict:
        out, err, t0, code, problem = _Kept(), _Kept(), time.monotonic(), None, ""
        try:
            code = box.commands.run(cmd, user="user", timeout=timeout + _SLACK_S, retain_output=False,
                                    shell=["bash", "-c", _SHELL + " # ", "hatch", str(timeout)],
                                    on_stdout=out.add, on_stderr=err.add).exit_code
        except _e2b().CommandExitException as exc:
            code = exc.exit_code
        except _e2b().TimeoutException:
            problem = f"timeout after {timeout}s"
        except Exception as exc:
            problem = f"{plain(exc)}。命令可能跑过也可能没有，没有重跑"
        ms = int((time.monotonic() - t0) * 1000)
        timed_out = problem.startswith("timeout") or code in (124, 137) and ms >= timeout * 1000
        if timed_out:
            code, problem = None, f"timeout after {timeout}s"
        a, b = out.text[:MAX_OUTPUT], err.text[:MAX_OUTPUT]
        return {"exit": code, "stdout": a, "stderr": b, "output": a + b, "timed_out": timed_out, "ms": ms,
                "truncated": out.full or err.full or len(out.text) > MAX_OUTPUT or len(err.text) > MAX_OUTPUT,
                **({"error": problem} if problem else {})}

    @staticmethod
    def _gone(box) -> bool:
        """机器是不是真没了。问不到的不算：可能只是网络抖了一下。"""
        try:
            return not box.is_running(request_timeout=5)
        except Exception as exc:
            _log.warning("没问到 E2B 那台机器还在不在：%s", type(exc).__name__)
            return False

    # -- 复制：没有。文件只有一份，复制出来的会和主机器抢着写 --
    def parse_checkpoint(self, raw: str) -> str:
        raise ValueError("E2B 这一端不能复制一台。")

    def owns_handle(self, handle: str) -> bool:
        return False
