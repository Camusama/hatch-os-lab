"""微型虚拟机 provider：E2B 上的一台沙箱，经官方 SDK 用。文件不在机器里，在 R2 上的用户目录。

- 机器随时可以没有：闲置就停（E2B 的 pause），被删了下一条命令再建一台。装过的包跟着机器走，会没；文件不会。
- /workspace 就是 R2 上那个目录（services/microvm/hatch_fs.py 挂上），页面和助手不开机器也能改同一份（services/fileserver/microvm_api.py）。
- 每条命令跑完等改动都传到 R2 才算完；没传完会在结果里说。命令开始前，外面改过文件的先让机器重新列目录。
- 挂载用的凭证是临时的：只能碰这个目录，到点作废。命令用的账号读不到它。
- 出网：和另外两端同一份白名单，再加 R2；由平台在机器外面执行。不放行任何 DNS 服务器，名字写在 /etc/hosts。
"""
import json
import logging
import os
import pathlib
import shlex
import time
import urllib.parse
import uuid

from agent.compute.vm_base import VMProvider
from agent.storage import files_client

_log = logging.getLogger(__name__)
TEMPLATE = "hatch-sandbox"  # services/microvm/build_template.py 建的
_FS_TOOL = pathlib.Path(__file__).resolve().parents[4] / "services/microvm/hatch_fs.py"
_FS_PATH = "/usr/local/sbin/hatch-fs"
_RUN = "/run/hatch"         # 只有 root 进得去：临时凭证和 rclone 的控制口都在里面
_DIR_CACHE_S = 30           # 目录列表缓存几秒。平时靠 refresh 看到外面的改动，这是兜底；调短了 git 这类要翻很多文件夹的会很慢
_NOT_MOUNTED = "hatch: workspace is not mounted"
# 跑用户命令的外壳：目录没挂上就不跑，免得写进机器自己的盘；到时限真停掉
_SHELL = ("mountpoint -q /workspace || { echo '" + _NOT_MOUNTED + "' >&2; exit 97; }; "
          "cd /workspace && exec timeout -k 2 \"$1\" bash -lc \"$2\"")
IDLE_S = 120                # 闲置多久停机：醒来只要半秒，不用久等
CREDENTIAL_S = 12 * 3600
_RENEW_S = 3600             # 凭证剩不到这么久就换一份
_FLUSH_S = 45               # 跑完最多等多久把改动传完
_SLACK_S = 15               # 让机器里先报超时
MAX_OUTPUT = 8000           # 每路最多给回多少字，与另外几端一致
_KEEP = 256 * 1024
# 与 services/egressgate/app.py 的默认白名单同一份，tests/microvm_tests.py 守着
EGRESS_ALLOW = ("wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
                "pypi.org,files.pythonhosted.org")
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


class MicrovmProvider(VMProvider):
    """只有一台主机器，cell 名 "sandbox"。凭 metadata 认它，不记编号。"""

    name = "e2b"

    def __init__(self):
        self._label = os.environ.get("E2B_SANDBOX_LABEL", "main")
        self._id = ""
        self._replaced = False                    # 上次那台在外面没了，现在这台是新建的，还没说过
        self._listed_at = 0.0                     # 机器那边的目录列表至少新到什么时候（本机的单调钟）
        self._good_until: dict[str, float] = {}   # 机器编号 → 挂载凭证的到期时间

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
        try:
            files_client.microvm.changed_ago()
        except files_client.FilesError:
            return "存它文件的服务没有响应"
        return ""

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

    def _connect(self, timeout: int):
        """连上主机器，睡着的会醒，没有就建。"""
        e2b = _e2b()
        if self._id:
            try:
                return e2b.Sandbox.connect(self._id, timeout=timeout, **self._key())
            except e2b.NotFoundException:   # 在外面被删了
                self._good_until.pop(self._id, None)
                self._id, self._replaced = "", True
        box = self._oldest_alive(timeout) or self._create(timeout)
        self._id = box.sandbox_id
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
        host = urllib.parse.urlparse(files_client.microvm.mount(900)["endpoint"]).netloc
        made = _e2b().Sandbox.create(
            TEMPLATE, timeout=timeout, metadata={"hatch": self._label}, network=network(host),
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

    def _make_ready(self, box) -> None:
        """目录挂着、凭证还够用。不够就换一份重新挂；还在用这个目录的后台程序会停。"""
        if self._good_until.get(box.sandbox_id, 0) - time.time() > _RENEW_S:
            return
        until = int(self._root(box, f"[ -x {_FS_PATH} ] && {_FS_PATH} ready || echo 0"))   # 别的副本可能已经挂好了
        if until - time.time() > _RENEW_S:
            self._good_until[box.sandbox_id] = until
            return
        given = {**files_client.microvm.mount(CREDENTIAL_S), "dir_cache_s": _DIR_CACHE_S, "renew_s": _RENEW_S}
        letter = f"{_RUN}/given-{uuid.uuid4().hex[:8]}.json"
        host = urllib.parse.urlparse(given["endpoint"]).netloc
        names = [d for d in network(host)["allow_out"] if "*" not in d] + list(_ALSO_NAMED)
        self._root(box, f"install -d -m700 {_RUN} && : > /etc/resolv.conf && sed -i '/# hatch$/d' /etc/hosts && "
                        f"echo {shlex.quote(f'{_ANY_IP} ' + ' '.join(names) + ' # hatch')} >> /etc/hosts")
        box.files.write(_FS_PATH, _FS_TOOL.read_text(), user="root")
        box.files.write(letter, json.dumps(given), user="root")
        self._root(box, f"chmod 755 {_FS_PATH} && {_FS_PATH} mount {letter}")
        self._good_until[box.sandbox_id] = given["expires_at"]

    def create(self, cell: str) -> dict:
        box = self._connect(IDLE_S)
        self._make_ready(box)
        return {"name": box.sandbox_id, "status": "running"}

    def start(self, cell: str) -> str | None:
        try:
            self.create(cell)
        except Exception as exc:
            return _plain(exc)
        return None

    def stop(self, cell: str) -> str | None:
        """先把改动传完再停。内存和开着的程序留着，醒来接着跑。"""
        try:
            if self.state(cell) != "running":
                return None
            box = self._connect(IDLE_S)
            if box.sandbox_id in self._good_until:
                self._flush(box)
            box.pause(**self._key())
            for _ in range(20):   # 平台的名单晚一点才跟上，跟上了才算睡下，免得面板又跳回醒着
                if self.state(cell) != "running":
                    break
                time.sleep(0.25)
        except Exception as exc:
            return _plain(exc)
        return None

    def destroy(self, cell: str) -> str | None:
        """删掉机器。文件在 R2，不受影响。"""
        try:
            for found in self._found():
                _e2b().Sandbox.kill(found.sandbox_id, **self._key())
                self._good_until.pop(found.sandbox_id, None)
            self._id = ""
        except Exception as exc:
            return _plain(exc)
        return None

    def list_cells(self) -> list[str]:
        return [s.sandbox_id for s in self._found()]

    # -- 命令 --
    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15) -> dict:
        """session 不起作用：每条命令独立，cwd 和变量不保留。"""
        r = self._exec_once(cmd, timeout)
        if r["exit"] == 97 and _NOT_MOUNTED in r["stderr"]:   # 目录没挂上，命令没有跑：挂好再来
            self._good_until.pop(self._id, None)
            r = self._exec_once(cmd, timeout)
        return r

    def _exec_once(self, cmd: str, timeout: int) -> dict:
        box = self._connect(timeout + _SLACK_S + _FLUSH_S + IDLE_S)
        self._make_ready(box)
        self._see_outside_changes(box)
        replaced, self._replaced = self._replaced, False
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
            problem = f"{_plain(exc)}。命令可能跑过也可能没有，没有重跑"
        ms = int((time.monotonic() - t0) * 1000)
        timed_out = problem.startswith("timeout") or code in (124, 137) and ms >= timeout * 1000
        if timed_out:
            code, problem = None, f"timeout after {timeout}s"
        unsaved = "" if problem and self._gone(box) else self._unsaved(box)
        lost = bool(problem or unsaved) and self._gone(box)
        if lost:
            timed_out, unsaved, problem = False, "", "机器在命令跑到一半时没了"
            self._good_until.pop(box.sandbox_id, None)
            self._id = ""
        problem = "；".join(p for p in (problem, unsaved) if p)
        a, b = out.text[:MAX_OUTPUT], err.text[:MAX_OUTPUT]
        return {"exit": code, "stdout": a, "stderr": b, "output": a + b, "timed_out": timed_out, "ms": ms,
                "truncated": out.full or err.full or len(out.text) > MAX_OUTPUT or len(err.text) > MAX_OUTPUT,
                **({"error": problem} if problem else {}), **({"lost": True} if lost else {}), **({"replaced": True} if replaced else {})}

    @staticmethod
    def _gone(box) -> bool:
        """机器是不是真没了。问不到的不算：可能只是网络抖了一下。"""
        try:
            return not box.is_running(request_timeout=5)
        except Exception as exc:
            _log.warning("没问到 E2B 那台机器还在不在：%s", type(exc).__name__)
            return False

    def _see_outside_changes(self, box) -> None:
        asked = time.monotonic()
        if asked - files_client.microvm.changed_ago() >= self._listed_at:
            self._root(box, f"{_FS_PATH} refresh")
            self._listed_at = asked

    def _flush(self, box, wait: int = _FLUSH_S) -> dict:
        return json.loads(self._root(box, f"{_FS_PATH} flush {wait}", wait + 20))

    def _unsaved(self, box) -> str:
        """改动都到 R2 了是空串，否则说清楚。"""
        try:
            left = self._flush(box)
        except Exception as exc:
            self._good_until.pop(box.sandbox_id, None)   # 下次重新挂
            return f"没能确认改动都存好了（{_plain(exc)}）"
        n = left["left"] + left["failed"]
        return f"还有 {n} 个文件没传完，机器开着时会接着传" if n else ""

    # -- 脚本型技能：也在用户目录里，看和存不用开机 --
    def skills(self, cell: str) -> list[dict]:
        try:
            items = files_client.microvm.list_dir(self.SKILLS_DIR)["items"]
        except files_client.FilesError as exc:
            if exc.code == 404:
                return []
            raise
        return [{"name": i["name"], "bytes": i["size"]} for i in items if i["type"] == "file"]

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        self._check_skill_name(name)
        files_client.microvm.write(f"{self.SKILLS_DIR}/{name}", content)
        return {"saved": name}

    # -- 留底：和文件在一起，不用开机 --
    def files_apart(self, cell: str) -> bool:
        return True

    def files_area(self, cell: str) -> str:
        return "microvm"

    def checkpoint(self, cell: str, name: str = "") -> dict:
        return files_client.microvm.checkpoint(name)

    def list_checkpoints(self, cell: str) -> list[dict]:
        return files_client.microvm.checkpoints()

    def release_files(self, cell: str) -> None:
        """整个目录要换掉之前先让机器放开它，用着它的程序会停；下一条命令再挂上，那时要等换完才拿得到凭证。
        睡着的也要叫醒来放：它内存里可能还开着旧文件，醒来会写回去。"""
        state = self.state(cell)
        if state == "absent":
            return
        if state == "unknown":
            raise RuntimeError("查不到 E2B 那台机器的状态，没有动它的文件")
        box = self._connect(IDLE_S)
        self._good_until.pop(box.sandbox_id, None)
        self._root(box, f"[ ! -x {_FS_PATH} ] || {_FS_PATH} release")

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        self.release_files(cell)
        return files_client.microvm.restore_checkpoint(checkpoint_id)

    # -- 复制：没有。文件只有一份，复制出来的会和主机器抢着写 --
    def parse_checkpoint(self, raw: str) -> str:
        raise ValueError("E2B 这一端不能复制一台。")

    def owns_handle(self, handle: str) -> bool:
        return False


def _plain(exc: Exception) -> str:
    """SDK 的报错可能很长，只留头一句；里面不会有 key，它只放在请求头里。"""
    return (str(exc).strip() or type(exc).__name__).splitlines()[0][:200]
