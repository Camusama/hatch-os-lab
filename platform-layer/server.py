#!/usr/bin/env python3
"""平台层：住在 VM 外面，管三件事——守门、排队、唤醒。设计与差距见 docs/platform-layer.md。

用法：/usr/bin/python3 platform-layer/server.py <配置.json>
控制口是一个只有本用户能开的 unix 套接字（VM 里的容器够不着），见 Control。
"""
import asyncio
import json
import os
import pathlib
import sys
import time

from door import PageDoor
from relay import Service
from vm import VM, FileService, VMError

WATCH_S = 20           # 多久核对一次 VM 是不是被别人开了或关了
FILES_S = 3            # 多久看一眼文件服务还应不应答
RETRY_AFTER_S = 30     # 刚叫醒失败过，这段时间里新来的流量直接报失败，不反复冷启动


class Gate:
    """VM 的状态和谁在用它。状态只有四个：asleep / waking / awake / going_to_sleep。"""

    def __init__(self, vm, log, files=None):
        self.vm, self.log, self.files = vm, log, files
        self.state, self.since = "asleep", time.time()
        self.active, self.last_traffic = 0, time.time()
        self.last_wake, self.error, self.failed_at = None, None, None
        self._lock, self._wake = asyncio.Lock(), None

    def is_awake(self):
        return self.state == "awake"

    def enter(self):
        self.active += 1
        self.last_traffic = time.time()

    def leave(self):
        self.active -= 1
        self.last_traffic = time.time()

    def _set(self, state, **why):
        self.log("state", before=self.state, now=state, **why)
        self.state, self.since = state, time.time()

    def status(self):
        return {"state": self.state, "since": self.since, "active_connections": self.active,
                "idle_s": 0 if self.active else round(time.time() - self.last_traffic, 1),
                "last_wake": self.last_wake, "error": self.error, "machine": self.vm.machine()}

    async def ensure_awake(self, reason, retry=False):
        """已经醒着就立刻返回；同时来多少个都只启动一次。叫不醒抛 VMError。"""
        if self.is_awake():
            return
        if self._wake is None or self._wake.done():
            if self.failed_at and not retry and time.monotonic() - self.failed_at < RETRY_AFTER_S:
                raise VMError(self.error)
            self._wake = asyncio.ensure_future(self._do_wake(reason))
        await asyncio.shield(self._wake)

    async def _do_wake(self, reason):
        async with self._lock:   # 正在往下停的，等它停完再叫醒
            if not self.is_awake():
                await self._bring_up(reason)

    async def _bring_up(self, reason):
        self._set("waking", reason=reason)
        try:
            if self.files:   # 里面有要挂文件的，文件服务得先在
                await self.files.ensure()
            took = await self.vm.wake()
        except (VMError, OSError) as exc:
            self.error, self.failed_at = str(exc), time.monotonic()
            self._set("asleep", error=self.error)
            raise VMError(self.error) from exc
        self.error = self.failed_at = None
        self.last_wake = {"at": time.time(), "reason": reason, **took}
        self.last_traffic = time.time()
        self._set("awake", reason=reason, **took)

    async def sleep(self, idle_s):
        """停整台 VM。返回 None 表示睡下了，否则是没睡的原因。idle_s=0 是主人手动点的。"""
        async with self._lock:
            return None if self.state == "asleep" else await self._put_down(idle_s)

    async def renew(self):
        """换一台新机器：正常停下 → 删掉旧的，留下数据盘 → 起新的。返回 None 表示换好了，否则是没换成的原因。"""
        async with self._lock:
            refused = None if self.state == "asleep" else await self._put_down(0)
            if refused:
                return refused
            try:
                await self.vm.replace()
                await self._bring_up("new machine")
            except (VMError, OSError, ValueError) as exc:
                self.log("renew_failed", error=str(exc))
                return f"没换成：{exc}"
            return None

    async def _put_down(self, idle_s):
        now = self.status()
        if now["active_connections"]:
            return "还有连接在用 VM"
        if now["idle_s"] < idle_s:
            return "刚刚还有人用过 VM"
        t0 = time.monotonic()
        self._set("going_to_sleep", manual=idle_s == 0)   # 从这一刻起新来的连接都先留住
        try:
            await self.vm.stop()
        except (VMError, OSError) as exc:
            self.log("sleep_failed", error=str(exc))
            await self._back_up()
            return f"没停下来：{exc}"
        self._set("asleep", took_s=round(time.monotonic() - t0, 1))
        return None

    async def _back_up(self):
        """停到一半失败：恢复到醒着。"""
        try:
            await self.vm.undo_stop()
            await self._bring_up("sleep failed")
        except (VMError, OSError) as again:
            self.log("undo_failed", error=str(again))
            if self.state != "asleep":
                self._set("asleep", error=str(again))

    async def watch(self):
        """有人绕过这里直接开关了 VM，也要认得出来。"""
        while True:
            try:
                if not self._lock.locked():
                    up = await self.vm.running()
                    if not self._lock.locked():
                        if up and self.state == "asleep":
                            await self.ensure_awake("found running")
                        elif not up and self.is_awake():
                            self._set("asleep", reason="stopped from outside")
            except (VMError, OSError) as exc:
                self.log("watch_failed", error=str(exc))
            await asyncio.sleep(WATCH_S)


async def keep_files(files, log):
    """VM 睡不睡都不影响它：隔几秒看一眼，没应答就重新起。"""
    while True:
        try:
            await files.ensure()
        except (VMError, OSError) as exc:
            log("files_failed", error=str(exc))
        await asyncio.sleep(FILES_S)


class Control:
    """GET /status；POST /wake 等到醒了才答（?auto=1 是程序叫的，刚失败过就不再冷启动）；POST /sleep?idle_s=900 闲够了才停，idle_s=0 是手动；
    POST /renew 换一台新机器，数据盘留着，换好才答。"""

    def __init__(self, gate):
        self.gate = gate

    async def handle(self, reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            method, target = head.split(b"\r\n")[0].decode().split()[:2]
            code, body = await self._route(method, target)
        except (ValueError, OSError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError) as exc:
            code, body = 400, {"error": f"bad request: {type(exc).__name__}"}
        try:
            data = json.dumps(body, ensure_ascii=False).encode()
            writer.write(f"HTTP/1.0 {code} X\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
            await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()

    async def _route(self, method, target):
        path, _, query = target.partition("?")
        if (method, path) == ("GET", "/status"):
            return 200, self.gate.status()
        if (method, path) == ("POST", "/wake"):
            try:
                await self.gate.ensure_awake("asked", retry=query != "auto=1")
            except VMError as exc:
                return 503, {**self.gate.status(), "error": str(exc)}
            return 200, self.gate.status()
        if (method, path) == ("POST", "/sleep"):
            if not query.startswith("idle_s="):   # 不写清楚就不停
                return 400, {"error": "idle_s required"}
            refused = await self.gate.sleep(max(0.0, float(query[len("idle_s="):])))
            return (409, {**self.gate.status(), "error": refused}) if refused else (200, self.gate.status())
        if (method, path) == ("POST", "/renew"):
            refused = await self.gate.renew()
            return (409, {**self.gate.status(), "error": refused}) if refused else (200, self.gate.status())
        return 404, {"error": "not found"}


def logger(path):
    out = open(path, "a", buffering=1, encoding="utf-8")

    def log(event, **fields):
        out.write(json.dumps({"ts": round(time.time(), 3), "event": event, **fields}, ensure_ascii=False) + "\n")
    return log


async def main(cfg):
    state_dir = pathlib.Path(cfg["state_dir"]).expanduser()
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    log = logger(state_dir / "platform.log")
    vm = VM(cfg, state_dir)
    files = FileService(cfg["files"], log, state_dir) if "files" in cfg else None
    gate = Gate(vm, log, files)
    for name, svc in cfg["services"].items():
        await Service(name, svc["listen"], svc["upstream"], True, gate, log).start()
        if "observe" in svc:
            await Service(name + ":observe", svc["observe"], svc["upstream"], False, gate, log).start()
    for name, svc in cfg.get("pages", {}).items():
        await PageDoor(name, svc["listen"], svc["upstream"], gate, log).start()
    sock = state_dir / "control.sock"
    if sock.exists():
        sock.unlink()
    os.umask(0o077)
    await asyncio.start_unix_server(Control(gate).handle, str(sock))
    log("up", pid=os.getpid())
    await asyncio.gather(gate.watch(), *([keep_files(files, log)] if files else []))


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        config = json.load(f)
    asyncio.run(main(config))
