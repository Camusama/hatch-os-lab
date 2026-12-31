"""开关那一台 VM。所有 colima / docker 命令只从这里出去，每一条都写明落点。"""
import asyncio
import json
import os
import pathlib
import shutil
import time

HOMELAB = ("/Volumes/Homelab", str(pathlib.Path.home() / ".colima"))   # 另外两台 VM，碰都不许碰
_INSPECT = "{{.Name}} {{.State.Running}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}"


class VMError(Exception):
    pass


class VM:
    def __init__(self, cfg, state_dir):
        home = pathlib.Path(cfg["colima_home"]).expanduser().resolve()
        for other in HOMELAB:
            if home == pathlib.Path(other) or pathlib.Path(other) in home.parents:
                raise VMError(f"{home} 不是 hatch 的 VM，拒绝启动")
        if not home.name.startswith(".colima-"):
            raise VMError(f"{home} 不像专用 VM 的目录，拒绝启动")
        self.home, self.cfg = home, cfg
        self.kept_config = pathlib.Path(state_dir) / "colima-while-renewing.yaml"
        self.machine_file = pathlib.Path(state_dir) / "machine.json"
        self._put_config_back()   # 上次换机器换到一半被打断：配置先放回去，接着起新的
        self._home_is_there()
        self.record = pathlib.Path(state_dir) / "running-before-sleep.json"
        self.env = {"HOME": str(pathlib.Path.home()), "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                    "COLIMA_HOME": str(home), "DOCKER_HOST": f"unix://{home}/default/docker.sock",
                    # colima 每次启动都会改写一个叫 colima 的 docker context；给它一份自己的，不碰主人那份
                    "DOCKER_CONFIG": str(pathlib.Path(state_dir) / "docker")}

    def _home_is_there(self):
        """COLIMA_HOME 指向的目录不在时，colima 不报错，而是悄悄改用 ~/.colima，等于另起一台空 VM
        （2026-12-29 演练时撞上的）。所以每次动它之前都要看目录还在不在。"""
        if not (self.home / "default" / "colima.yaml").is_file():
            raise VMError(f"{self.home} 里没有这台 VM 的配置，不敢动 colima")

    def _put_config_back(self):
        config = self.home / "default" / "colima.yaml"
        if self.kept_config.is_file() and self.home.is_dir():
            if not config.is_file():
                config.parent.mkdir(exist_ok=True)
                shutil.copyfile(self.kept_config, config)
            self.kept_config.unlink()

    def machine(self):
        """现在这台是第几台、什么时候换上的；从没换过是 None。"""
        try:
            return json.loads(self.machine_file.read_text())
        except FileNotFoundError:
            return None

    def _data_disk(self):
        """数据盘多大。它在，而且 colima 记着格式化过，才敢换机器：不然新机器会把它当新盘格式化。"""
        noted = json.loads((self.home / "_store" / "colima.json").read_text())
        disk = self.home / "_lima" / "_disks" / "colima" / "datadisk"
        if not noted.get("disk_formatted") or not disk.is_file():
            raise VMError("没认出这台 VM 的数据盘，不敢换机器")
        return disk.stat().st_size

    async def replace(self):
        """把已经停好的这台删掉，只留数据盘和配置；下一次 wake() 起的就是一台新的。
        必须先正常关机（stop）：直接删，刚写的东西还没落盘，会变成空文件（2026-12-31 在一次性的 VM 上撞见的）。"""
        if await self.running():
            raise VMError("VM 还开着，不能换")
        size = self._data_disk()
        shutil.copyfile(self.home / "default" / "colima.yaml", self.kept_config)
        try:
            await self._must("colima", "delete", "--force", "--profile", "default", timeout=60)   # 不带 --data：数据盘留着
        finally:
            self._put_config_back()
        if self._data_disk() != size:
            raise VMError("换机器之后数据盘大小变了，先不启动")
        number = (self.machine() or {"number": 1})["number"] + 1
        self.machine_file.write_text(json.dumps({"number": number, "since": time.time()}))

    async def _run(self, *argv, timeout):
        p = await asyncio.create_subprocess_exec(
            *argv, env=self.env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, start_new_session=True)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), timeout)
        except asyncio.TimeoutError:
            p.kill()
            await p.wait()
            raise VMError(f"{argv[0]} {argv[1]} 超过 {timeout} 秒") from None
        return p.returncode, out.decode("utf-8", "replace").strip()

    async def _must(self, *argv, timeout=60):
        code, out = await self._run(*argv, timeout=timeout)
        if code:
            raise VMError(f"{' '.join(argv[:3])}：{out[-300:]}")
        return out

    async def running(self):
        self._home_is_there()
        code, out = await self._run("colima", "status", timeout=20)
        if code == 0 and self.env["DOCKER_HOST"] not in out:
            raise VMError("colima 答的是另一台 VM，不动它")
        return code == 0

    async def _containers(self):
        """名字 → (在跑吗, 健康状态)。"""
        ids = (await self._must("docker", "ps", "-aq")).split()
        rows = (await self._must("docker", "inspect", "-f", _INSPECT, *ids)).splitlines() if ids else []
        return {n.lstrip("/"): (up == "true", health) for n, up, health in (r.split() for r in rows)}

    async def stop(self):
        """记下现在谁在跑 → 收尾（等 HatchOS VM 的文件都传到 R2）→ 停整台 VM。里层本来就睡着的沙箱不记，醒来也不替它开。"""
        up = sorted(n for n, (on, _) in (await self._containers()).items() if on)
        if self.cfg["identity"] not in up:
            raise VMError(f"这台 VM 里没有在跑的 {self.cfg['identity']}，不确定是不是它，不停")
        tmp = self.record.with_suffix(".tmp")
        tmp.write_text(json.dumps(up))
        tmp.replace(self.record)
        for step in self.cfg.get("before_stop", []):
            await self._must("docker", *step, timeout=90)
        self._home_is_there()
        await self._must("colima", "stop", timeout=180)
        if await self.running():
            raise VMError("colima stop 说成功了，但 VM 还在跑")

    async def undo_stop(self):
        """停到一半失败：把已经收掉的重新开起来（VM 还在的话）。"""
        if await self.running():
            for step in self.cfg.get("undo_stop", []):
                await self._must("docker", *step, timeout=90)

    async def wake(self):
        """启动 VM，等该在的容器都在跑、探测口都应答。返回各段耗时（秒）。
        该在的 = 睡前那份名单；没有名单（平台层自己重启、VM 本来就开着，或 Mac 重启过）只等常驻服务，
        沙箱和同伴睡没睡由编排层管。名单用完就删：留着的话，下次平台层重启会拿它去等早就各自睡下的沙箱。"""
        t0, took = time.monotonic(), {}
        if not await self.running():
            await self._must("colima", "start", timeout=400)
        took["vm_s"] = round(time.monotonic() - t0, 1)
        try:
            expected = json.loads(self.record.read_text())
        except (OSError, ValueError):
            expected = self.cfg["required"]
        started, waiting = False, "容器"
        deadline = time.monotonic() + self.cfg.get("ready_timeout_s", 180)
        while time.monotonic() < deadline:
            try:
                now = await self._containers()
            except VMError as exc:   # 刚开机 docker 还没答话，或列名单的间隙有个临时容器没了：再看一次
                waiting = str(exc)
                await asyncio.sleep(0.5)
                continue
            missing = [n for n in expected if n not in now]
            if missing:   # 睡着期间被删掉的不等，但要说出来
                raise VMError(f"睡前在跑的容器不见了：{', '.join(missing)}")
            late = self.cfg.get("start_last", [])
            down = [n for n in expected if not now[n][0]]
            sick = [n for n in expected if now[n][1] not in ("-", "healthy")]
            if down and not started and not [n for n in down + sick if n not in late]:
                if await self._probes_answer():   # 要用文件的那几个，等文件挂好了再开
                    await self._must("docker", "start", *down)
                    started = True
                    continue
            if not down and not sick and await self._probes_answer():
                took["ready_s"] = round(time.monotonic() - t0, 1)
                self.record.unlink(missing_ok=True)
                return took
            waiting = ", ".join(down + sick) or "探测口"
            await asyncio.sleep(0.5)
        raise VMError(f"VM 起来了，但一直没等到：{waiting}")

    async def _probes_answer(self):
        for port, path in self.cfg["probes"]:
            if not await answers(port, path):
                return False
        return True


async def answers(port, path):
    """这个口有 HTTP 应答就算数（不带口令，401/403 也说明服务起来了）。问的是我们自己发的探测，不是用户的请求。"""
    async def ask():
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            writer.write(f"GET {path} HTTP/1.0\r\nHost: probe\r\n\r\n".encode())
            line = await reader.readline()
            return line.startswith(b"HTTP/") and line.split()[1] < b"500"
        finally:
            writer.close()
    try:
        return await asyncio.wait_for(ask(), 4)
    except (OSError, asyncio.TimeoutError, IndexError):
        return False


class FileService:
    """文件服务（services/fileserver/r2api.py）：这台 Mac 上的一个小进程，直接读写 R2，不住在 VM 里。
    这里只管它一直开着：没应答就（重新）起。平台层退出时它跟着退，下次一起回来。"""

    def __init__(self, cfg, log, state_dir):
        root = pathlib.Path(__file__).resolve().parents[1]
        self.command = [part if str(part).startswith("-") else str(root / part) for part in cfg["command"]]
        self.probe, self.log, self.out = cfg["probe"], log, pathlib.Path(state_dir) / "files.log"
        self.ready_timeout_s = cfg.get("ready_timeout_s", 20)
        self._child, self._lock = None, asyncio.Lock()

    async def ensure(self):
        if await answers(*self.probe):
            return
        async with self._lock:
            if await answers(*self.probe):   # 排队等锁时别人已经起好了
                return
            await self._stop()
            self.log("files_starting")
            with open(self.out, "ab") as out:
                self._child = await asyncio.create_subprocess_exec(
                    *self.command, stdin=asyncio.subprocess.PIPE,   # 这头一断它就知道该退了
                    stdout=out, stderr=out)
            deadline = time.monotonic() + self.ready_timeout_s
            while time.monotonic() < deadline and self._child.returncode is None:
                if await answers(*self.probe):
                    self.log("files_ready")
                    return
                await asyncio.sleep(0.2)
            raise VMError(f"文件服务没有起来，原因在 {self.out}")

    async def _stop(self):
        """还活着却不应答的，先收掉自己起的那一个。"""
        if self._child and self._child.returncode is None:
            self._child.kill()
            await self._child.wait()
