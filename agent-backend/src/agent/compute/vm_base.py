"""VM provider 的接口基类。契约说明见 vmprovider.py。"""
import base64
import os
import re
import shlex

_CHUNK = 6000  # base64 字符数/次 exec：低于本地守护进程 8000 字的截断线


class VMProvider:
    """provider 接口基类。子类只实现 exec 与各机器动作；
    文件进出统一走 exec 分块，两个 provider 共用同一套实现。"""

    name = "base"

    def manages(self, cell: str) -> bool:
        raise NotImplementedError

    def missing(self) -> str:
        """没配好的原因，空 = 可以用。"""
        return ""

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

    def read_files(self, cell: str) -> str | None:
        """刚醒来时真的去读一次它的文件。读得到是 None；文件跟着机器走的没有「挂没挂上」这回事，也是 None。"""
        return None

    def wake_host(self, cell: str) -> bool:
        """cell 所在的整台机器要是睡着，先叫醒；返回刚才是不是真的睡着。叫不醒抛 RuntimeError。"""
        return False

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
    _CKPT = re.compile(r"[0-9]{13}-[0-9a-f]{6}")   # 文件服务给的留底编号

    def files_apart(self, cell: str) -> bool:
        """文件不在机器里、在常开的存储服务那边：看和改都不用叫醒它，恢复前要让它先睡下。"""
        return False

    def files_area(self, cell: str) -> str:
        """files_apart 的，文件在哪一处（files_client.AREAS 的名字）。"""
        return "sandbox"

    def release_files(self, cell: str) -> None:
        """整个文件夹要换成另一版之前，先让机器放开它。睡醒由 cells.py 管的不用：那边已经先让它睡下了。"""

    def checkpoint(self, cell: str, name: str = "") -> dict:
        raise NotImplementedError

    def list_checkpoints(self, cell: str) -> list[dict]:
        raise NotImplementedError

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        raise NotImplementedError

    # ---- 脚本型技能：存在 VM 里的脚本，按名字跑。没有专门守护进程的后端用这套通用实现 ----
    SKILLS_DIR = ".hatch-skills"   # 相对 VM 的家目录
    _SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

    def skills(self, cell: str) -> list[dict]:
        out = self._must_exec(cell, f"cd ~ && mkdir -p {self.SKILLS_DIR} && cd {self.SKILLS_DIR} && "
                                    "for f in *; do [ -f \"$f\" ] && echo \"$(wc -c < \"$f\") $f\"; done; true")
        return [{"name": n, "bytes": int(b)} for b, n in
                (ln.split(None, 1) for ln in out.splitlines() if ln.strip())]

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        self._check_skill_name(name)
        home = self._must_exec(cell, "echo ~").strip()
        self.write_file(cell, f"{home}/{self.SKILLS_DIR}/{name}", content.encode())
        return {"saved": name}

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15) -> dict:
        self._check_skill_name(name)
        have = {s["name"] for s in self.skills(cell)}
        name = name if name in have else name + ".py"
        if name not in have:
            return {"error": f"no such skill: {name}"}
        run = "python3 -P" if name.endswith(".py") else "sh"
        # args 与本地守护进程一样按 shell 参数串解释：能调技能的人本来就能直接跑命令
        return self.exec(cell, f"{run} ~/{self.SKILLS_DIR}/{name} {args}", timeout=timeout)

    def _check_skill_name(self, name: str) -> None:
        if not self._SKILL_NAME.fullmatch(name):
            raise ValueError("bad skill name")

    # ---- fork：句柄由 provider 按 fork_id 给出，调用方存下来、原样传回，不解释它 ----
    # 登记、路由、数量上限在 agent/compute/forks.py。先要句柄再复制，是为了能先登记后动机器。
    local_resources = False   # fork 占本机内存：受数量上限约束，并纳入闲置休眠

    def fork_handle(self, fork_id: str) -> str:
        raise NotImplementedError

    def owns_handle(self, handle: str) -> bool:
        raise NotImplementedError

    def parse_checkpoint(self, raw: str) -> str:
        """把用户给的检查点编号整理成 fork 用的；空 = 当前状态。格式不对抛 ValueError。"""
        raise NotImplementedError

    def fork(self, cell: str, handle: str, from_checkpoint: str = "") -> str:
        """复制 cell 成 handle 指的那台并启动。"""
        raise NotImplementedError

    def destroy_fork(self, handle: str) -> None:
        """删机器和它的全部数据；本来就不存在也算成功，可重复执行。"""
        raise NotImplementedError
