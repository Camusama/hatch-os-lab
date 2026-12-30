"""Sprites provider：云端的一台整机，经官方 HTTP 接口用（sprites_client.py）。对照与实测见 docs/sprites-comparison.md。

- 命令：每条独立，从 /workspace 开始；时限由云端执行，到点真停掉。
- 睡与醒：闲置 30 秒平台自己停（只留文件，进程不留），下一条命令自动叫醒，不用先开机。
- 留底与恢复：平台的检查点，整台机器的文件都在里面。复制：从检查点另开一台。
- 共享文件夹：/workspace/shared ⇄ 家目录 workspace/（shared_files.py）。平台自己睡时不打招呼，
  所以不等「睡前」，每条命令跑完就交回去。
- 出网：和本机出口门同一份白名单，由平台在机器外面执行。没核对过白名单的机器不跑命令。
"""
import base64
import contextlib
import json
import os
import re
import time
import urllib.parse

from agent import shared_files, sprites_client as api
from agent.vm_base import VMProvider

WORKDIR = "/workspace"
SHARED = f"{WORKDIR}/shared"
MAX_OUTPUT = 8000          # 每路最多给回多少字，与本地沙箱一致
_KEEP_BYTES = 256 * 1024   # 收输出时每路最多留多少，免得刷屏的命令撑爆内存
_ARG_MAX = 8000            # 接口每个参数最多 8192 字节，再长改用脚本文件
_CHECK_S = 600             # 多久重新核对一次出网规则
_NET_SLACK_S = 45          # 叫醒加往返的余量：让云端先报超时
# 与 services/egressgate/app.py 的默认白名单同一份，tests/cloud_tests.py 守着
EGRESS_ALLOW = ("wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
                "pypi.org,files.pythonhosted.org")
_READ = ("import base64,sys; f=open(sys.argv[1],'rb'); f.seek(int(sys.argv[2])); "
         "print(end=base64.b64encode(f.read(int(sys.argv[3]))).decode())")
_UP = {"running": "running", "warm": "sleeping", "suspended": "sleeping", "cold": "sleeping"}


def egress_rules() -> list[dict]:
    names = os.environ.get("SPRITES_EGRESS_ALLOW", EGRESS_ALLOW).split(",")
    allow = [{"domain": d.strip().lower(), "action": "allow"} for d in names if d.strip()]
    return [*allow, {"domain": "*", "action": "deny"}]   # 空表也不等于放开


def _same_rules(have, want) -> bool:
    """平台可能补上空字段，只比有值的；多一条少一条都不算同一份。"""
    def norm(rules):
        return sorted(json.dumps({k: v for k, v in r.items() if v}, sort_keys=True) for r in rules or [])
    return norm(have) == norm(want)


def _cut(text: str) -> tuple[str, bool]:
    return text[:MAX_OUTPUT], len(text) > MAX_OUTPUT


def _drain(events, want: str = "") -> dict | None:
    """把一个操作的进度流读完，返回最后一条（或指定类型的那条）。报错在 stream 里就抛了。"""
    last = None
    for event in events:
        if not want or event.get("type") == want:
            last = event
    if want and last is None:
        raise RuntimeError("云端没有说完就断了，结果不明")
    return last


class SpritesProvider(VMProvider):
    """cell 名："sandbox" 是主机器（SPRITES_MAIN_CELL），"sprite:<名>" 是复制出来的。"""

    name = "sprites"
    USER = "sprite"   # 机器里跑命令的账号

    def __init__(self):
        self._main = os.environ.get("SPRITES_MAIN_CELL", "hatch-sbx-main")
        self._ready: dict[str, float] = {}   # 机器名 → 上次核对完的时间

    def manages(self, cell: str) -> bool:
        # 只管执行命令的机器；同伴和运行时是本地基础设施
        return cell == "sandbox" or cell.startswith("sprite:")

    def resolve(self, cell: str) -> str:
        return self._main if cell == "sandbox" else cell.removeprefix("sprite:")

    def missing(self) -> str:
        if not api.token():
            return "未配置：还没有填云端的访问令牌"
        try:
            self.info("sandbox", timeout=5)
        except api.SpritesError as exc:
            return "未配置：云端不认这个访问令牌" if exc.status in (401, 403) else str(exc)
        except api.Unreachable:
            return "云端没有响应"
        return ""   # 机器还没建也算配好：第一条命令会建

    # -- 机器 --
    def info(self, cell: str, timeout: float = 20) -> dict | None:
        """看一眼，不会叫醒它。没有这台是 None。"""
        try:
            return api.call("GET", api.sprite(self.resolve(cell)), timeout=timeout)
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
            return {"error": f"云端没有 {self.resolve(cell)} 这台机器"}
        status = info.get("status")
        return {"ok": True, "status": status} if status in _UP else {"error": f"云端机器状态是 {status}", "status": status}

    def create(self, cell: str) -> dict:
        """没有就建。先不开机：出网规则和花费上限设好了才第一次启动。半途失败就删掉，不留没上锁的机器。"""
        info = self.info(cell)
        if info is None:
            name = self.resolve(cell)
            try:
                api.call("POST", "/sprites", {
                    "name": name, "start": False, "labels": ["hatch"], "url_settings": {"auth": "sprite"},
                    "config": {"max_cpus": int(os.environ.get("SPRITES_CPUS", "1")),
                               "max_ram_gb": float(os.environ.get("SPRITES_RAM_GB", "1")),
                               "auto_idle": "warm", "idle_timeout_ms": 30000}}, timeout=180)
            except api.SpritesError as exc:
                if exc.code != "already_exists":   # 别的副本刚建好：接着往下核对
                    raise
            else:
                try:
                    self._lock_down(name)
                except Exception:
                    self.destroy(cell)
                    raise
            info = self.info(cell) or {}
        self._make_ready(cell)
        return {"name": self.resolve(cell), "status": info.get("status")}

    def _lock_down(self, name: str) -> None:
        api.call("POST", api.sprite(name, "/policy/network"), {"rules": egress_rules()}, timeout=120)
        cents = int(os.environ.get("SPRITES_SPEND_LIMIT_CENTS", "500"))
        if cents:   # 要整个组织的令牌才设得了；用收窄的令牌时填 0，到 Fly 后台去设
            api.call("PUT", api.sprite(name), {"spend_limit": {"amount_cents": cents}})

    def _make_ready(self, cell: str) -> None:
        """跑命令之前：出网规则对得上，工作文件夹在。规则查不到就抛，不跑。"""
        name = self.resolve(cell)
        at = self._ready.get(name)
        if at is not None and time.monotonic() - at < _CHECK_S:
            return
        have = api.call("GET", api.sprite(name, "/policy/network")) or {}
        if not _same_rules(have.get("rules"), egress_rules()):
            api.call("POST", api.sprite(name, "/policy/network"), {"rules": egress_rules()}, timeout=120)
        r = self._run(name, ["sh", "-c", f"mkdir -p {SHARED} && chown sprite {WORKDIR} {SHARED}"], 30, user="root", dir_="/")
        if r["exit"] != 0:
            raise RuntimeError(f"云端机器的工作文件夹没建成：{r['stderr'][:200]}")
        self._ready[name] = time.monotonic()

    def start(self, cell: str) -> str | None:
        try:
            if self.info(cell) is None:
                self.create(cell)
            _drain(api.stream("POST", api.sprite(self.resolve(cell), "/start"), {}, timeout=120))
        except RuntimeError as exc:
            return None if getattr(exc, "code", "") == "already_running" else str(exc)
        return None

    def stop(self, cell: str) -> str | None:
        """睡下：只留文件，进程都停。睡前把共享文件夹再交一次（后台程序可能又改过）。"""
        try:
            if self.state(cell) in ("absent", "sleeping"):
                return None
            shared_files.hand_back(self, self.resolve(cell), SHARED, shared_files.snapshot())
        except Exception as exc:
            return f"共享文件夹没有交回来，先不睡：{exc}"[:300]
        try:
            _drain(api.stream("POST", api.sprite(self.resolve(cell), "/stop"), {}, timeout=120), "sprite_stopped")
        except RuntimeError as exc:
            return str(exc)
        return None

    def destroy(self, cell: str) -> str | None:
        self._ready.pop(self.resolve(cell), None)
        try:
            api.call("DELETE", api.sprite(self.resolve(cell)), timeout=60)
        except RuntimeError as exc:
            return None if getattr(exc, "status", 0) == 404 else str(exc)
        return None

    def list_cells(self) -> list[str]:
        out, token = [], ""
        while True:
            page = api.call("GET", "/sprites?prefix=hatch-" + (f"&continuation_token={token}" if token else "")) or {}
            out += [s["name"] for s in page.get("sprites", [])]
            token = page.get("next_continuation_token") or ""
            if not token:
                return out

    # -- 命令 --
    def _run(self, name: str, argv: list[str], timeout: int, user: str = "", dir_: str = "") -> dict:
        """跑一条，收输出。连接断了不重跑：可能已经跑过了。"""
        body = {"argv": argv, "dir": dir_ or WORKDIR, "timeout_ms": timeout * 1000}
        if user:
            body["user"] = user
        got, full = {"stdout": "", "stderr": ""}, False
        t0 = time.monotonic()

        def result(exit_=None, **more) -> dict:
            out, cut1 = _cut(got["stdout"])
            err, cut2 = _cut(got["stderr"])
            return {"exit": exit_, "stdout": out, "stderr": err, "output": out + err, "truncated": cut1 or cut2 or full,
                    "timed_out": False, "ms": int((time.monotonic() - t0) * 1000), "raw": got["stdout"], **more}
        try:
            for event in api.stream("POST", api.sprite(name, "/exec"), body, timeout=timeout + _NET_SLACK_S):
                kind = event.get("type")
                if kind in got:
                    room = _KEEP_BYTES - len(got[kind])
                    full = full or len(event.get("data", "")) > room
                    got[kind] += event.get("data", "")[:max(room, 0)]
                elif kind == "exec":
                    return result(event.get("exit_status"))
        except api.SpritesError as exc:
            if exc.code == "exec_timeout":
                return result(error=f"timeout after {timeout}s", timed_out=True)
            if exc.code == "exec_stream_lost":
                return result(error="和云端的连接断了，命令可能跑完了也可能没有，没有重跑")
            if exc.status == 404:   # 机器在外面被删了：下次重新核对
                self._ready.pop(name, None)
            raise
        except api.Unreachable as exc:
            return result(error=f"{exc}。命令可能跑过也可能没有，没有重跑")
        return result(error="云端没有给出结果，命令可能跑过也可能没有，没有重跑")

    def _argv(self, name: str, cmd: str) -> list[str]:
        if len(cmd.encode()) <= _ARG_MAX:
            return ["bash", "-lc", cmd]
        path = f"/tmp/hatch-{shared_files.sha(cmd.encode())[:16]}.sh"
        self.put(name, path, cmd.encode())
        return ["bash", "-l", path]

    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15) -> dict:
        """session 不起作用：每条命令独立，cwd 和变量不保留。返回里的 note 是要一起告诉用户的话。"""
        name = self.resolve(cell)
        try:
            self._make_ready(cell)
        except api.SpritesError as exc:
            if exc.status != 404 or cell != "sandbox":
                raise
            self.create(cell)   # 主机器第一次用时才建；复制出来的没了就是没了
        notes, home = [], None
        if cell == "sandbox":   # 复制出来的那台是拿来试的，不往家目录交东西
            try:
                home = shared_files.snapshot()
                before = shared_files.bring(self, name, SHARED, home)
                if home.skipped:
                    notes.append("这些文件搬不到云端（不是文本或太大太多）：" + "、".join(home.skipped[:5]))
            except Exception as exc:
                home = None
                notes.append(f"家目录的共享文件夹这次没有同步：{exc}"[:200])
        r = self._run(name, self._argv(name, cmd), timeout)
        r.pop("raw")
        if home is not None:
            try:
                left = shared_files.hand_back(self, name, SHARED, home, before)
                if left:
                    notes.append("这些文件没有交回家目录（不是文本或太大太多）：" + "、".join(left[:5]))
            except Exception as exc:
                notes.append(f"共享文件夹里改过的文件没有交回家目录：{exc}"[:200])
        return {**r, "note": "；".join(notes)} if notes else r

    # -- 在机器里做的小活：不给用户看，出错就抛 --
    def must(self, name: str, argv: list[str], user: str = "") -> str:
        r = self._run(name, argv, 60, user=user, dir_="/")
        if r.get("error") or r["exit"] != 0:
            raise RuntimeError(r.get("error") or r["stderr"][:200] or f"exit {r['exit']}")
        return r["raw"]

    def put(self, name: str, path: str, data: bytes) -> None:
        """经文件接口写，逐字节原样。写出来的归 root，要给命令改的由调用方改回来。"""
        api.call("PUT", api.sprite(name, "/fs/write") + "?path=" + urllib.parse.quote(path), data, timeout=60)

    def read(self, name: str, path: str) -> bytes:
        step, out = 150_000, b""   # 编码后要小于 _KEEP_BYTES
        while True:
            part = base64.b64decode(self.must(name, ["python3", "-c", _READ, path, str(len(out)), str(step)]))
            out += part
            if len(part) < step:
                return out

    # -- 文件 --
    def write_file(self, cell: str, path: str, data: bytes) -> None:
        name = self.resolve(cell)
        self.put(name, path, data)
        self.must(name, ["chown", "sprite", path], user="root")

    def read_file(self, cell: str, path: str) -> bytes:
        return self.read(self.resolve(cell), path)

    # -- 留底与恢复 --
    def checkpoint(self, cell: str, name: str = "") -> dict:
        self.create(cell)
        made = ""
        for event in api.stream("POST", api.sprite(self.resolve(cell), "/checkpoint"), {"comment": name.encode()[:500].decode(errors="ignore")}, timeout=180):
            found = re.search(r"ID:\s*(\S+)", str(event.get("data", "")))
            made = found[1] if found else made
        if not made:
            raise RuntimeError("云端没有说留底的编号，不能确定留成了，先列一下看看")
        return {"id": made, "target": "sandbox", "name": name,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    def list_checkpoints(self, cell: str) -> list[dict]:
        if self.info(cell) is None:
            return []
        rows = api.call("GET", api.sprite(self.resolve(cell), "/checkpoints")) or []
        return [{"id": c["id"], "target": "sandbox", "name": c.get("comment") or "", "created_at": c.get("create_time")}
                for c in rows]

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        """整台退回去。共享文件夹属于家目录，不跟着退：下一条命令会按家目录的再拿一份。"""
        name = self.resolve(cell)
        _drain(api.stream("POST", api.sprite(name, "/restore"), {"id": checkpoint_id}, timeout=300), "restore")
        self._ready.pop(name, None)
        files = None
        with contextlib.suppress(RuntimeError, ValueError):   # 只是报个数，恢复本身已经成功
            files = int(self.must(name, ["sh", "-c", f"find {WORKDIR} -type f | wc -l"]))
        return {"restored": checkpoint_id, "files": files}

    # -- 复制 --
    def fork_handle(self, fork_id: str) -> str:
        return "sprite:hatch-sandbox-" + fork_id.removeprefix("fork-")

    def owns_handle(self, handle: str) -> bool:
        return handle.startswith("sprite:")

    def parse_checkpoint(self, raw: str) -> str:
        cid = raw.strip()
        if cid and not re.fullmatch(r"v[0-9]+", cid):
            raise ValueError("from_checkpoint 格式不对：从 list_checkpoints 取版本号（如 v3），或留空。")
        return cid

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        """平台只能从检查点复制：没指定就先给现在的样子留一个底。出网规则会跟过去，花费上限要重新设。"""
        source = self.parse_checkpoint(from_checkpoint) or self.checkpoint(cell, "复制前自动留底")["id"]
        name = self.resolve(handle)
        _drain(api.stream("POST", api.sprite(self.resolve(cell), "/fork"), {"id": source, "new_sprite_name": name},
                          timeout=300), "fork")
        self._lock_down(name)
        return handle

    def destroy_fork(self, handle: str) -> None:
        err = self.destroy(handle)
        if err:
            raise RuntimeError(err)
