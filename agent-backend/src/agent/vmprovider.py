"""VM provider 层：三层架构的最底层，唯一允许碰 VM 细节的地方。

三层（硬隔离，只经接口调用，不许跨层直连内部实现）：

  Agent loop 层   LangGraph 图与工具：决定「要做什么」，经 runtime 层办事，
                  不知道 cell 是容器还是云上的机器。
  runtime 层      graph.py 的 cell 管理：登记（cell_activity / forks 表）、
                  路由、审批门、活动时间、休眠策略。只调本模块的接口，
                  代码里不出现 docker / compose / fly 字样。
  provider 层     本模块：真正消费 VM 的一层，可插拔、按 VM_BACKEND 选——
                  VM_BACKEND=local   自研 provider：Colima 容器 + compose +
                                     sandbox 守护进程（经 edge/sentinel 调用），
                                     检查点是 /workspace + /skills 的 tar 快照。
                  VM_BACKEND=vps     同一套自研实现，机器换成远端 VPS
                                     （docs/vps-deploy.md）：docker 与各端点
                                     经 SSH 隧道，compose 定义叠 VPS 那层。
                  VM_BACKEND=sprites Fly.io Sprites provider：fly CLI 消费
                                     Sprites 本尊（整机 FS 检查点、fork、
                                     冷停/唤醒都是它原生能力）。

provider 内部细节（CLI 语法、docker 参数、compose 服务名、检查点编号
格式、Sprites 的 v1/v2 版本号）不得漏到接口以上：runtime 只拿不透明的
cell 名与检查点 id，格式由各 provider 自己解释。

接口契约（方法集 = runtime 层今天真实用到的动作，不多不少）：
- start/stop(cell) -> str | None     None = 成功，字符串 = 失败原因
                                     （沿用旧 _compose 的返回约定）
- probe(cell) -> dict                没有 "error" 键 = 已就绪
- create(cell) -> dict               机器不存在就建出来并启动；已存在则
                                     返回现状。返回 {name, status, ...}
- destroy(cell) -> str | None        幂等：本来就不存在也算成功
- exec(cell, cmd, session, timeout) -> {"exit", "output", "ms", ...}
                                     output 是 stdout+stderr 合流（与本地
                                     守护进程的既有契约一致）。session 是
                                     可选会话标识：本地 provider 有持久
                                     shell；Sprites 的 exec 是无状态的，
                                     不保证 cwd/环境跨调用保留（命令须
                                     自包含），这是接口明示的差异。
- write_file / read_file(cell, path, bytes)
                                     经各 provider 自己的 exec 通道分块
                                     base64 进出（本地守护进程有 8000 字
                                     输出截断，分块绕开；Sprites 同理）。
- checkpoint(cell, name) -> meta     meta["id"] 是不透明 id
- list_checkpoints(cell) -> [meta]
- restore(cell, id) -> {"restored": id, "files": int | None}
- fork(cell, new_name, from_checkpoint) -> 新 cell 名（机器级克隆；
                                     登记与路由是 runtime 层的事）

令牌与凭据：Sprites 走 fly CLI 的本地登录态（或环境里的 FLY_API_TOKEN，
fly CLI 自己认）；本模块不读、不存任何令牌。VM_BACKEND 只从环境读，
默认 local，默认行为与拆分前逐字一致。
"""
import base64
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import time
import urllib.error
import urllib.request

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]

# hatch 栈的 docker 落点：唯一配置点。读环境变量 DOCKER_HOST，无则默认专用 VM
# ~/.colima-hatch。所有 docker / docker compose 子进程都经 _docker_env() 显式带上它，
# 绝不依赖系统默认 docker context（那是 homelab 的日常指向，不许动）。
_DEFAULT_DOCKER_HOST = "unix://" + str(pathlib.Path.home() / ".colima-hatch/default/docker.sock")


def _docker_env() -> dict:
    env = dict(os.environ)
    env["DOCKER_HOST"] = os.environ.get("DOCKER_HOST") or _DEFAULT_DOCKER_HOST
    return env


_CHUNK = 6000  # base64 字符数/次 exec：低于本地守护进程 8000 字的截断线


class VMProvider:
    """provider 接口基类。子类只实现 _exec_raw 与各机器动作；
    文件进出统一走 exec 分块，两个 provider 共用同一套实现。"""

    name = "base"

    def manages(self, cell: str) -> bool:
        raise NotImplementedError

    # ---- 生命周期 ----
    def start(self, cell: str) -> str | None:
        raise NotImplementedError

    def stop(self, cell: str) -> str | None:
        raise NotImplementedError

    def probe(self, cell: str) -> dict:
        raise NotImplementedError

    def is_up(self, cell: str) -> bool | None:
        """机器此刻开着没有，只看不动、不进 cell。None = 查不到。"""
        raise NotImplementedError

    # ---- 只读查看（界面 info 弹窗用，见 archinfo.py） ----
    def containers(self) -> dict[str, dict]:
        """整套栈的容器现状，按服务名索引。"""
        raise NotImplementedError

    def read_live(self, container: str, sh: str) -> str:
        """在运行中的容器里跑一条只读命令。"""
        raise NotImplementedError

    def docker_host(self) -> str:
        raise NotImplementedError

    def create(self, cell: str) -> dict:
        raise NotImplementedError

    def destroy(self, cell: str) -> str | None:
        raise NotImplementedError

    def list_cells(self) -> list[str]:
        raise NotImplementedError

    # ---- 执行 ----
    def exec(self, cell: str, cmd: str, session: str | None = None,
             timeout: int = 15) -> dict:
        raise NotImplementedError

    def _must_exec(self, cell: str, cmd: str, timeout: int = 60) -> str:
        r = self.exec(cell, cmd, timeout=timeout)
        if r.get("error"):
            raise RuntimeError(f"exec 失败（{cell}）：{r['error']}")
        if r.get("exit") != 0:
            raise RuntimeError(f"exec 退出码 {r.get('exit')}（{cell}）：{r.get('output', '')[:200]}")
        return r.get("output", "")

    # ---- 文件进出（经 exec 分块 base64，两个 provider 共用） ----
    def write_file(self, cell: str, path: str, data: bytes) -> None:
        b64 = base64.b64encode(data).decode()
        d = os.path.dirname(path) or "."
        tmp = path + ".vp-tmp"
        self._must_exec(cell, f"mkdir -p -- {shlex.quote(d)} && : > {shlex.quote(tmp + '.b64')}")
        for i in range(0, len(b64), _CHUNK):
            self._must_exec(cell, f"printf %s {shlex.quote(b64[i:i + _CHUNK])} "
                                  f">> {shlex.quote(tmp + '.b64')}")
        self._must_exec(cell, f"base64 -d {shlex.quote(tmp + '.b64')} > {shlex.quote(tmp)} "
                              f"&& mv {shlex.quote(tmp)} {shlex.quote(path)} "
                              f"&& rm -f {shlex.quote(tmp + '.b64')}")

    def read_file(self, cell: str, path: str) -> bytes:
        q = shlex.quote(path)
        n = int(self._must_exec(cell, f"base64 -w0 -- {q} | tr -d '\\n' | wc -c").strip())
        parts = []
        off = 0
        while off < n:
            parts.append(self._must_exec(
                cell, f"base64 -w0 -- {q} | tr -d '\\n' | tail -c +{off + 1} "
                      f"| head -c {_CHUNK}").strip())
            off += _CHUNK
        return base64.b64decode("".join(parts))

    # ---- 检查点 ----
    def checkpoint(self, cell: str, name: str = "") -> dict:
        raise NotImplementedError

    def list_checkpoints(self, cell: str) -> list[dict]:
        raise NotImplementedError

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        raise NotImplementedError

    # ---- fork（机器级；登记/路由在 runtime 层） ----
    def fork(self, cell: str, new_name: str, from_checkpoint: str = "") -> str:
        raise NotImplementedError


# ================= 自研 provider：Colima 容器 + compose + 守护进程 =================

class LocalProvider(VMProvider):
    """自研那一套：cell 是 Colima 里的容器（compose 命名 cell + docker
    动态 fork），命令与检查点经 edge -> sentinel 打到 cell 内的守护进程。
    本类是拆分前 graph.py 里 docker/compose/edge 调用的原样归置，
    行为不变。"""

    name = "local"

    def manages(self, cell: str) -> bool:
        return True  # 本地 provider 是兜底：任何 compose cell 都归它管

    def _docker_env(self) -> dict:
        return _docker_env()

    # -- 内部：edge 调用（与 graph._edge 同语义，provider 自己的一份） --
    def _edge(self, path: str, obj: dict | None, main_agent: bool = False,
              method: str = "POST", timeout: int = 15) -> dict:
        headers = {"Content-Type": "application/json"}
        if main_agent:
            headers["X-Main-Agent-Token"] = os.environ.get("MAIN_AGENT_TOKEN", "")
        req = urllib.request.Request(
            os.environ.get("EDGE_URL", "http://localhost:18080") + path,
            data=None if obj is None else json.dumps(obj).encode(),
            headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return {"error": exc.read().decode()[:200], "status": exc.code}
        except Exception as exc:
            return {"error": f"edge unreachable: {exc}"}

    def _compose(self, verb: str, cell: str) -> str | None:
        """docker compose stop/start 一个 cell。成功返回 None，失败返回原因。
        fork-<hexid> 不在 compose 里，是 docker 动态容器 hatch-sandbox-<hexid>，
        直接 docker start/stop（卷与容器都保留，休眠只释放内存）。"""
        cmd = (["docker", verb, f"hatch-sandbox-{cell.removeprefix('fork-')}"]
               if cell.startswith("fork-") else ["docker", "compose", verb, cell])
        try:
            p = subprocess.run(cmd, cwd=_REPO_ROOT, env=self._docker_env(),
                               capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return str(exc)
        return None if p.returncode == 0 else p.stderr.strip()[-300:] or f"exit {p.returncode}"

    def start(self, cell: str) -> str | None:
        return self._compose("start", cell)

    def stop(self, cell: str) -> str | None:
        return self._compose("stop", cell)

    def is_up(self, cell: str) -> bool | None:
        name = (f"hatch-sandbox-{cell.removeprefix('fork-')}" if cell.startswith("fork-")
                else f"hatch-{cell}")
        try:
            p = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                               env=self._docker_env(), capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return p.stdout.strip() == "true" if p.returncode == 0 else None

    # 容器环境变量里有口令，只有这几个允许带出 provider
    _ENV_SHOWN = ("DEV", "VOL", "HTTP_PROXY")

    def containers(self) -> dict[str, dict]:
        ids = self._docker("ps", "-aq", "--filter", "label=com.docker.compose.service", timeout=8).split()
        raw = json.loads(self._docker("inspect", *ids, timeout=8)) if ids else []
        label = "com.docker.compose."
        project = next((c["Config"]["Labels"][label + "project"] for c in raw
                        if c["Name"] == "/hatch-sandbox"), None)
        out = {}
        for c in raw:
            labels = c["Config"]["Labels"]
            if labels[label + "project"] != project:
                continue
            env = dict(e.split("=", 1) for e in c["Config"]["Env"] or [] if "=" in e)
            # 停着的容器 NetworkSettings 里没有端口，用配置里的映射
            binds = c["HostConfig"]["PortBindings"] or {}
            out[labels[label + "service"]] = {
                "name": c["Name"].lstrip("/"), "image": c["Config"]["Image"],
                "running": c["State"]["Running"],
                "ports": [{"host_ip": b["HostIp"] or "0.0.0.0", "host_port": int(b["HostPort"]),
                           "container_port": int(k.split("/")[0])}
                          for k, bs in binds.items() for b in bs or [] if b["HostPort"]],
                "mounts": [{"path": m["Destination"], "source": m.get("Name") or m["Source"]}
                           for m in sorted(c["Mounts"], key=lambda m: m["Destination"])],
                "env": {k: env[k] for k in self._ENV_SHOWN if k in env}}
        return out

    def read_live(self, container: str, sh: str) -> str:
        return self._docker("exec", container, "sh", "-c", sh, timeout=8)

    def docker_host(self) -> str:
        return self._docker_env()["DOCKER_HOST"]

    def probe(self, cell: str) -> dict:
        """经 edge 探一个 cell，返回里没有 error 就是通了。"""
        if cell == "sandbox":
            return self._edge("/sandbox/journal", None, main_agent=True,
                              method="GET", timeout=5)
        if cell.startswith("fork-"):
            return self._edge(f"/sandbox/journal?env={cell}", None, main_agent=True,
                              method="GET", timeout=5)
        return self._edge(f"/received-{cell.removeprefix('peer-')}", None,
                          method="GET", timeout=5)

    def create(self, cell: str) -> dict:
        """命名 cell 是 compose 服务：up -d 即建并启动（幂等）。"""
        try:
            p = subprocess.run(["docker", "compose", "up", "-d", cell], cwd=_REPO_ROOT, env=self._docker_env(),
                               capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"compose up {cell}：{exc}") from exc
        if p.returncode:
            raise RuntimeError(f"compose up {cell}：{p.stderr.strip()[-300:]}")
        return {"name": cell, "status": "running"}

    def destroy(self, cell: str) -> str | None:
        return (f"本地命名 cell {cell} 是 compose 部署的一部分，provider 不销毁；"
                "动态 fork 用 destroy_fork")

    def list_cells(self) -> list[str]:
        try:
            p = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], env=self._docker_env(),
                               capture_output=True, text=True, timeout=30)
            return [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
        except (OSError, subprocess.TimeoutExpired):
            return []

    # -- exec：cell 名即路由——sandbox 是主沙箱，fork-<id> 是 fork 沙箱 --
    @staticmethod
    def _env_of(cell: str) -> str:
        return "main" if cell == "sandbox" else cell

    def exec(self, cell: str, cmd: str, session: str | None = None,
             timeout: int = 15) -> dict:
        env = self._env_of(cell)
        path = "/sandbox/exec" if env == "main" else f"/sandbox/exec?env={env}"
        r = self._edge(path, {"cmd": cmd, "session": session, "timeout": timeout},
                       main_agent=True, timeout=timeout + 30)
        return r

    # -- 检查点：只有主沙箱有检查点存储（fork 的守护进程挂的是空 tmpfs） --
    def _checkpoints_edge(self, suffix: str = "", obj: dict | None = None) -> dict:
        return self._edge(f"/sandbox/checkpoints{suffix}", obj, main_agent=True,
                          method="GET" if obj is None else "POST", timeout=140)

    def checkpoint(self, cell: str, name: str = "") -> dict:
        if cell != "sandbox":
            raise RuntimeError("本地 provider 只有主沙箱有检查点")
        r = self._checkpoints_edge(obj={"name": name})
        if "error" in r:
            raise RuntimeError(f"建检查点失败：{r['error']}")
        return r

    def list_checkpoints(self, cell: str) -> list[dict]:
        if cell != "sandbox":
            raise RuntimeError("本地 provider 只有主沙箱有检查点")
        r = self._checkpoints_edge()
        if "error" in r:
            raise RuntimeError(f"列检查点失败：{r['error']}")
        return r.get("checkpoints", [])

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        if cell != "sandbox":
            raise RuntimeError("本地 provider 只有主沙箱有检查点")
        cid = checkpoint_id.removeprefix("sbx-")
        r = self._checkpoints_edge(f"/{cid}/restore", {})
        if "error" in r:
            raise RuntimeError(f"恢复失败：{r['error']}")
        return r

    # -- fork 机器活：compose 定义翻译 + 建卷 + 灌数据 + docker run --
    def _docker(self, *args: str, timeout: int = 60) -> str:
        """跑一条 docker 命令，返回 stdout；失败抛 RuntimeError。"""
        try:
            p = subprocess.run(["docker", *args], cwd=_REPO_ROOT, env=self._docker_env(),
                               capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"docker {args[0]}：{exc}"[:300]) from exc
        if p.returncode:
            raise RuntimeError(f"docker {args[0]}：{p.stderr.strip()[-300:]}")
        return p.stdout

    def _fork_run_args(self, cfg: dict, hexid: str, ws: str, skills: str) -> list[str]:
        """把 compose 里 sandbox 服务的定义翻成 docker run 参数，不另存一份。
        出现这里不认识的字段就报错：宁可 fork 不成，也不能悄悄少一条隔离设置。"""
        svc = cfg["services"]["sandbox"]
        unknown = {k for k, v in svc.items() if v} - {
            "build", "image", "container_name", "networks", "volumes", "environment",
            "restart", "read_only", "tmpfs", "cap_drop", "mem_limit", "cpus"}
        if unknown:
            raise RuntimeError(f"compose 的 sandbox 定义有 fork 还不支持的字段：{sorted(unknown)}")
        args = ["run", "-d", "--name", f"hatch-sandbox-{hexid}",
                "--label", f"hatch.fork=fork-{hexid}",
                "--network", cfg["networks"]["sandboxzone"]["name"],
                "--network-alias", f"sandbox-{hexid}",
                "-v", f"{ws}:/workspace", "-v", f"{skills}:/skills",
                # 不挂检查点卷：里面是主沙箱的快照。守护进程启动要这个目录，给个空的
                "--tmpfs", "/checkpoints:size=1m"]
        for k, v in (svc.get("environment") or {}).items():
            args += ["-e", f"{k}={v}"]
        for t in svc.get("tmpfs") or []:
            args += ["--tmpfs", t]
        for c in svc.get("cap_drop") or []:
            args += ["--cap-drop", c]
        if svc.get("read_only"):
            args.append("--read-only")
        for key, flag in (("restart", "--restart"), ("mem_limit", "--memory"), ("cpus", "--cpus")):
            if svc.get(key):
                args += [flag, str(svc[key])]
        return args + [svc["image"]]

    def _fork_fill(self, cfg: dict, checkpoint: str, ws: str, skills: str) -> None:
        """往两个新卷里灌数据：checkpoint 为空取主沙箱两个卷的当前内容，否则取归档。"""
        vols = cfg["volumes"]
        if checkpoint:
            # 用沙箱镜像里的 checkpoints.py，不用 alpine 的 tar：busybox 不认归档里的
            # PAX 头，中文名和超长文件名会解错
            self._docker("run", "--rm", "--network", "none",
                         "-v", f"{vols['checkpoints_data']['name']}:/checkpoints:ro",
                         "-v", f"{ws}:/workspace", "-v", f"{skills}:/skills",
                         cfg["services"]["sandbox"]["image"], "python3", "-c",
                         "import sys, checkpoints; checkpoints.Store('/checkpoints', 'sbx', 'sandbox', "
                         "{'workspace': '/workspace', 'skills': '/skills'}).restore(sys.argv[1])",
                         checkpoint, timeout=120)
        else:
            self._docker("run", "--rm", "--network", "none",
                         "-v", f"{vols['sandbox_ws']['name']}:/from/ws:ro",
                         "-v", f"{vols['sandbox_skills']['name']}:/from/skills:ro",
                         "-v", f"{ws}:/to/ws", "-v", f"{skills}:/to/skills",
                         "alpine", "sh", "-c",
                         "set -eo pipefail; for d in ws skills; do "
                         "tar -C /from/$d -cf - . | tar -C /to/$d -xpf -; done", timeout=120)

    def fork_machine(self, hexid: str, checkpoint: str = "") -> dict:
        """建一个 fork 沙箱的机器部分（容器+两卷），返回登记要的名字。
        登记 forks 表、改 sentinel 路由状态是 runtime 层调用方的事。"""
        fork_id, container = f"fork-{hexid}", f"hatch-sandbox-{hexid}"
        ws, skills = f"{fork_id}-ws", f"{fork_id}-skills"
        cfg = json.loads(self._docker("compose", "config", "--format", "json", "sandbox"))
        run_args = self._fork_run_args(cfg, hexid, ws, skills)
        for vol in (ws, skills):
            self._docker("volume", "create", "--label", f"hatch.fork={fork_id}", vol)
        self._fork_fill(cfg, checkpoint, ws, skills)
        self._docker(*run_args)
        return {"fork_id": fork_id, "container": container,
                "ws_volume": ws, "skills_volume": skills}

    def destroy_fork(self, container: str, *volumes: str) -> None:
        """删容器和卷；本来就不存在也算成功，可重复执行。"""
        self._docker("rm", "-f", container)
        self._docker("volume", "rm", "-f", *volumes)

    def fork(self, cell: str, new_name: str, from_checkpoint: str = "") -> str:
        raise RuntimeError("本地 fork 要带 forks 表登记，走 fork_machine + runtime 登记")


class VpsProvider(LocalProvider):
    """同一套自研栈，部署在远端 VPS 上（deploy/vps/hatch-vps.sh）。
    机器动作与 LocalProvider 完全相同，差别只有 docker/compose 指向哪里：
    DOCKER_HOST 是隧道转发过来的 socket，compose 定义取部署时那份 stack.env。
    端点（EDGE_URL、HOME_API_URL、LOGINAGENT_URL、DATABASE_URL）沿用既有变量，
    由 `hatch-vps.sh consume on` 一并写好。

    缺配置就拒绝启动，绝不回落到本机默认值：半套指 VPS、半套指本机时，
    停机和建 fork 会落到生产栈上。"""

    name = "vps"

    def __init__(self):
        host = os.environ.get("DOCKER_HOST", "")
        self._stack_env = os.environ.get("VPS_STACK_ENV", "")
        if not host or host == _DEFAULT_DOCKER_HOST:
            raise RuntimeError("VM_BACKEND=vps 但 DOCKER_HOST 没指向 VPS；"
                               "用 deploy/vps/hatch-vps.sh consume <目标> on 配置")
        if not os.path.isfile(self._stack_env):
            raise RuntimeError("VM_BACKEND=vps 但 VPS_STACK_ENV 不是有效文件")
        missing = [k for k in ("EDGE_URL", "HOME_API_URL", "LOGINAGENT_URL",
                               "DATABASE_URL") if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"VM_BACKEND=vps 缺配置：{', '.join(missing)}")

    def _docker_env(self) -> dict:
        env = dict(os.environ)
        # stack.env 里每个变量都以它为准：compose 里进程环境优先于 env 文件，
        # 本进程恰好有同名变量时，解析结果会和 VPS 上那份不一致
        with open(self._stack_env, encoding="utf-8") as f:
            for line in f:
                k, eq, v = line.strip().partition("=")
                if eq and not k.startswith("#"):
                    env[k] = v[1:-1] if v[:1] == v[-1:] == "'" and len(v) > 1 else v
        return env


# ================= Sprites provider：fly CLI 消费 Sprites 本尊 =================

class SpritesProvider(VMProvider):
    """Fly.io Sprites：整台云端 Linux 机器。检查点/恢复/fork/冷停都是
    Sprites 原生能力，本类只做接口翻译。fly CLI 的登录态（或
    FLY_API_TOKEN）由 CLI 自己认，本类不碰令牌。

    cell 名映射（provider 内部细节，不外漏）：
    - "sandbox" -> 主 Sprite（SPRITES_MAIN_CELL，默认 hatch-sbx-main）
    - "sprite:<name>" 或裸 <name> -> 该 Sprite
    """

    name = "sprites"

    def __init__(self):
        self._fly = self._find_fly()
        self._org = os.environ.get("SPRITES_ORG", "")
        self._main = os.environ.get("SPRITES_MAIN_CELL", "hatch-sbx-main")

    @staticmethod
    def _find_fly() -> str:
        cand = [os.environ.get("FLY_BIN", ""), shutil.which("fly") or "",
                os.path.expanduser("~/.fly/bin/fly"),
                "/opt/homebrew/bin/fly", os.path.expanduser("~/.local/bin/fly")]
        for c in cand:
            if c and os.path.isfile(c) and os.access(c, os.X_OK):
                return c
        raise RuntimeError("找不到 fly CLI（找过 FLY_BIN / PATH / ~/.fly/bin / "
                           "/opt/homebrew/bin / ~/.local/bin）")

    def manages(self, cell: str) -> bool:
        # 只管执行 VM 这一类 cell；peer/runtime 是本地基础设施，不归 Sprites
        return cell == "sandbox" or cell.startswith("sprite:")

    def resolve(self, cell: str) -> str:
        if cell == "sandbox":
            return self._main
        return cell.removeprefix("sprite:")

    # -- 内部：fly 调用 --
    def _run(self, args: list[str], timeout: int = 120) -> tuple[int, str, str]:
        try:
            p = subprocess.run([self._fly, "sprites", *args],
                               capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"fly sprites {args[0]}：{exc}"[:300]) from exc
        return p.returncode, p.stdout, p.stderr

    def _org_args(self) -> list[str]:
        return ["-o", self._org] if self._org else []

    def info(self, cell: str) -> dict | None:
        rc, out, _ = self._run(["info", "-s", self.resolve(cell), "--json",
                                *self._org_args()], timeout=60)
        if rc != 0:
            return None
        try:
            return json.loads(out)
        except ValueError:
            return None

    def start(self, cell: str) -> str | None:
        info = self.info(cell)
        if info is None:
            return f"sprite {self.resolve(cell)} 不存在"
        if info.get("status") == "running":
            return None
        rc, _, err = self._run(["start", self.resolve(cell)], timeout=120)
        return None if rc == 0 else err.strip()[-300:] or f"exit {rc}"

    def stop(self, cell: str) -> str | None:
        info = self.info(cell)
        if info is None:
            return None  # 不存在 = 已停透，幂等
        if info.get("status") != "running":
            return None
        rc, _, err = self._run(["stop", "--cold", "--yes", self.resolve(cell)],
                               timeout=120)
        return None if rc == 0 else err.strip()[-300:] or f"exit {rc}"

    def is_up(self, cell: str) -> bool | None:
        try:
            info = self.info(cell)
        except RuntimeError:
            return None
        return None if info is None else info.get("status") == "running"

    def probe(self, cell: str) -> dict:
        info = self.info(cell)
        if info is None:
            return {"error": f"sprite {self.resolve(cell)} 不存在"}
        if info.get("status") == "running":
            return {"ok": True, "status": "running", "url": info.get("url")}
        return {"error": f"sprite 状态 {info.get('status')}", "status": info.get("status")}

    def create(self, cell: str) -> dict:
        info = self.info(cell)
        if info:
            return {"name": info["name"], "status": info.get("status"),
                    "url": info.get("url")}
        name = self.resolve(cell)
        rc, out, err = self._run(["create", "--skip-console", name,
                                  *self._org_args()], timeout=180)
        if rc != 0:
            raise RuntimeError(f"创建 sprite 失败：{err.strip()[-300:]}")
        m = re.search(r"https://\S+", out)
        info = self.info(cell) or {}
        return {"name": name, "status": info.get("status", "running"),
                "url": info.get("url") or (m.group(0) if m else None)}

    def destroy(self, cell: str) -> str | None:
        if self.info(cell) is None:
            return None
        rc, _, err = self._run(["destroy", "-s", self.resolve(cell),
                                "--yes", "--wait"], timeout=180)
        return None if rc == 0 else err.strip()[-300:] or f"exit {rc}"

    def list_cells(self) -> list[str]:
        rc, out, _ = self._run(["list", *self._org_args()], timeout=60)
        if rc != 0:
            return []
        return [ln.split()[0] for ln in out.splitlines() if ln.strip()]

    def exec(self, cell: str, cmd: str, session: str | None = None,
             timeout: int = 15) -> dict:
        # Sprites 的 exec 无状态：session 不生效（接口已明示），命令须自包含。
        # 它会自动唤醒冷停的 sprite。
        t0 = time.time()
        try:
            p = subprocess.run([self._fly, "sprites", "exec", "-s", self.resolve(cell),
                                "--", "bash", "-lc", cmd],
                               capture_output=True, text=True, timeout=timeout + 90)
        except subprocess.TimeoutExpired as exc:
            out = (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            return {"error": f"timeout after {timeout}s", "exit": None, "output": out}
        except OSError as exc:
            return {"error": f"fly exec 起不来：{exc}", "exit": None, "output": ""}
        output = p.stdout + p.stderr  # 本地契约是合流，这里对齐
        return {"exit": p.returncode, "output": output,
                "ms": int((time.time() - t0) * 1000)}

    # -- 检查点：Sprites 原生版本（v1、v2…），整机 FS --
    def checkpoint(self, cell: str, name: str = "") -> dict:
        rc, out, err = self._run(["checkpoint", "create", "-s", self.resolve(cell),
                                  "--comment", name or "", "--json"], timeout=300)
        if rc != 0:
            raise RuntimeError(f"建检查点失败：{err.strip()[-300:]}")
        d = json.loads(out)
        return {"id": d["checkpoint"], "target": "sandbox", "name": name,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    def list_checkpoints(self, cell: str) -> list[dict]:
        rc, out, err = self._run(["checkpoint", "list", "-s", self.resolve(cell),
                                  "--json"], timeout=60)
        if rc != 0:
            raise RuntimeError(f"列检查点失败：{err.strip()[-300:]}")
        return [{"id": c["id"], "target": "sandbox", "name": c.get("comment", ""),
                 "created_at": c.get("create_time")} for c in json.loads(out)]

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        rc, _, err = self._run(["restore", "-s", self.resolve(cell),
                                "--yes", checkpoint_id], timeout=300)
        if rc != 0:
            raise RuntimeError(f"恢复失败：{err.strip()[-300:]}")
        files = None
        try:
            out = self._must_exec(cell, "find \"$HOME\" -type f 2>/dev/null | wc -l",
                                  timeout=60)
            files = int(out.strip())
        except Exception:
            pass
        return {"restored": checkpoint_id, "files": files}

    def fork(self, cell: str, new_name: str, from_checkpoint: str = "") -> str:
        args = ["fork", self.resolve(cell), "--name", new_name, *self._org_args()]
        if from_checkpoint:
            args += ["--checkpoint", from_checkpoint]
        rc, _, err = self._run(args, timeout=300)
        if rc != 0:
            raise RuntimeError(f"fork 失败：{err.strip()[-300:]}")
        if self.info(new_name) is None:
            raise RuntimeError(f"fork 后看不到新 sprite {new_name}")
        return new_name


# ================= 注册表：runtime 层只经这里拿 provider =================

_local: LocalProvider | None = None
_sprites: SpritesProvider | None = None
_selected: VMProvider | None = None


def _backend() -> str:
    b = os.environ.get("VM_BACKEND", "local").strip().lower()
    if b not in ("local", "vps", "sprites"):
        raise RuntimeError(f"不认识的 VM_BACKEND={b}（local / vps / sprites）")
    return b


def local_provider() -> LocalProvider:
    """自研栈的 provider 单例：本机那套，或 VM_BACKEND=vps 时远端那套。"""
    global _local
    if _local is None:
        _local = VpsProvider() if _backend() == "vps" else LocalProvider()
    return _local


def sprites_provider() -> SpritesProvider:
    """Sprites provider 单例。与 VM_BACKEND 无关地可取：backend 切回
    local 后，存量 sprites fork 的 exec/销毁仍要按登记找到它。"""
    global _sprites
    if _sprites is None:
        _sprites = SpritesProvider()
    return _sprites


def get_provider() -> VMProvider:
    """按 VM_BACKEND 选 provider（默认 local）。进程级单例。"""
    global _selected
    if _selected is None:
        _selected = sprites_provider() if _backend() == "sprites" else local_provider()
    return _selected


def provider_for(cell: str) -> VMProvider:
    """这个 cell 归哪个 provider 管：选中的 provider 不管的（如 Sprites
    模式下的 peer cell）落回本地 provider。"""
    p = get_provider()
    return p if p.manages(cell) else local_provider()
