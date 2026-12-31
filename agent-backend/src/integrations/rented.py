"""租来的机器：外部服务（E2B、Sprites）上的一台，工作文件夹挂的是 R2 上的一个目录。

抽象停在服务给的接口上。每家只要接上这几样，别的都是同一套：
  _open(cell, 秒)       连上主机器，睡着的叫醒，没有就建。→ 这家自己认得的机器对象
  _id(box)              它的编号
  _root(box, 命令, 秒)  用 root 跑一句，出错就抛 → 输出
  _put(box, 路径, 内容) 用 root 写一个小文件
  _command(box, …)      跑用户的命令 → 结果字典，不管文件
  _gone(box)            机器是不是真没了
  _before_mount(box)    挂之前这家特有的准备（装挂载工具、放行 R2）

两家的接口都不能传个参数就把桶挂上，官方的办法也是在机器里跑一条挂载命令；这里用 services/r2mount/hatch_fs.py。
- 机器只拿到一份临时凭证：只能碰这一个目录，到点作废。R2 的主密钥不进机器。
- 每条命令跑完等改动都传到 R2 才算完；没传完会在结果里说。命令开始前，外面改过文件的先让机器重新列目录。
- 看、改、留版本都直接找 R2（files_client），不用开机器。
"""
import json
import logging
import pathlib
import re
import time
import urllib.parse
import uuid

from integrations.provider import VMProvider
from integrations.r2 import files_client
from integrations.r2.r2_mount import FLUSH_S, R2Mount

_log = logging.getLogger(__name__)
_FS_TOOL = pathlib.Path(__file__).resolve().parents[3] / "services/r2mount/hatch_fs.py"
_FS_PATH = "/usr/local/sbin/hatch-fs"
_RUN = "/run/hatch"         # 只有 root 进得去：临时凭证和 rclone 的控制口都在里面
_DIR_CACHE_S = 30           # 目录列表缓存几秒。平时靠 refresh 看到外面的改动，这是兜底；调短了 git 这类要翻很多文件夹的会很慢
CREDENTIAL_S = 12 * 3600
_RENEW_S = 3600             # 凭证剩不到这么久就换一份
NOT_MOUNTED = "hatch: workspace is not mounted"
# 目录没挂上就不跑，免得写进机器自己的盘
GUARD = "mountpoint -q /workspace || { echo '" + NOT_MOUNTED + "' >&2; exit 97; }; cd /workspace && exec "
# 与 services/egressgate/app.py 的默认白名单同一份，测试守着
EGRESS_ALLOW = ("wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
                "pypi.org,files.pythonhosted.org,deb.debian.org,registry.npmjs.org")


def plain(exc: Exception) -> str:
    """服务的报错可能很长，只留头一句；里面不会有 key，它只放在请求头里。"""
    return (str(exc).strip() or type(exc).__name__).splitlines()[0][:200]


class RentedVM(VMProvider):
    AREA = ""    # 文件在哪一处（files_client.AREAS 的名字）
    USER = ""    # 机器里跑命令的账号

    def __init__(self):
        self._mount = R2Mount(files_client.AREAS[self.AREA])
        self._good_until: dict[str, float] = {}   # 机器编号 → 挂载凭证的到期时间
        self._replaced = False                    # 上次那台在外面没了，现在这台是新建的，还没说过

    @property
    def area(self):
        return files_client.AREAS[self.AREA]

    def r2_host(self) -> str:
        """机器连 R2 要放行的那个名字。"""
        return urllib.parse.urlparse(self.area.mount(900)["endpoint"]).netloc

    def files_missing(self) -> str:
        try:
            self.area.changed_ago()
        except files_client.FilesError:
            return "存它文件的服务没有响应"
        return ""

    # -- 挂载 --
    def _tool(self, box):
        """在那台机器里跑挂载工具的办法，给 R2Mount 用。"""
        return lambda command, timeout: self._root(box, f"{_FS_PATH} {command}", timeout)

    def _make_ready(self, box) -> None:
        """目录挂着、凭证还够用。不够就换一份重新挂；还在用这个目录的后台程序会停。"""
        name = self._id(box)
        if self._good_until.get(name, 0) - time.time() > _RENEW_S:
            return
        until = int(self._root(box, f"[ -x {_FS_PATH} ] && {_FS_PATH} ready || echo 0"))   # 别的副本可能已经挂好了
        if until - time.time() > _RENEW_S:
            self._good_until[name] = until
            return
        given = {**self.area.mount(CREDENTIAL_S), "dir_cache_s": _DIR_CACHE_S, "renew_s": _RENEW_S, "user": self.USER}
        letter = f"{_RUN}/given-{uuid.uuid4().hex[:8]}.json"
        self._root(box, f"install -d -m700 {_RUN}")
        self._before_mount(box)
        self._put(box, _FS_PATH, _FS_TOOL.read_text())
        self._put(box, letter, json.dumps(given))
        self._root(box, f"chmod 755 {_FS_PATH} && {_FS_PATH} mount {letter}")
        self._good_until[name] = given["expires_at"]

    def _unsaved(self, box) -> str:
        """改动都到 R2 了是空串，否则说清楚。"""
        try:
            return self._mount.flush(self._tool(box))
        except Exception as exc:
            self._good_until.pop(self._id(box), None)   # 下次重新挂
            return f"没能确认改动都存好了（{plain(exc)}）"

    def _forget(self, box) -> None:
        """这台没了，下次重新找。"""
        self._good_until.pop(self._id(box), None)

    def _settle(self, box) -> None:
        """停机、留底之前：挂着的先传完。"""
        if self._id(box) in self._good_until:
            self._mount.flush(self._tool(box))

    # -- 命令 --
    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15) -> dict:
        """session 不起作用：每条命令独立，cwd 和变量不保留。"""
        r = self._exec_once(cell, cmd, timeout)
        if r["exit"] == 97 and NOT_MOUNTED in r["stderr"]:   # 目录没挂上，命令没有跑：挂好再来
            self._good_until.clear()
            r = self._exec_once(cell, cmd, timeout)
        return r

    def _exec_once(self, cell: str, cmd: str, timeout: int) -> dict:
        box = self._open(cell, timeout + FLUSH_S)
        self._make_ready(box)
        self._mount.see_outside_changes(self._tool(box))
        replaced, self._replaced = self._replaced, False
        r = self._command(box, cmd, timeout)
        gone = bool(r.get("error")) and self._gone(box)
        unsaved = "" if gone else self._unsaved(box)
        if gone or unsaved and self._gone(box):
            r.update(error="机器在命令跑到一半时没了", timed_out=False, lost=True)
            self._forget(box)
        elif unsaved:
            r["error"] = "；".join(p for p in (r.get("error"), unsaved) if p)
        return {**r, "replaced": True} if replaced else r

    # -- 脚本型技能：也在用户目录里，看和存不用开机 --
    SKILLS_DIR = ".hatch-skills"
    _SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

    def _check_skill_name(self, name: str) -> None:
        if not self._SKILL_NAME.fullmatch(name):
            raise ValueError("bad skill name")

    def skills(self, cell: str) -> list[dict]:
        try:
            items = self.area.list_dir(self.SKILLS_DIR)["items"]
        except files_client.FilesError as exc:
            if exc.code == 404:
                return []
            raise
        return [{"name": i["name"], "bytes": i["size"]} for i in items if i["type"] == "file"]

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        self._check_skill_name(name)
        self.area.write(f"{self.SKILLS_DIR}/{name}", content)
        return {"saved": name}

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15) -> dict:
        self._check_skill_name(name)
        have = {s["name"] for s in self.skills(cell)}
        name = name if name in have else name + ".py"
        if name not in have:
            return {"error": f"no such skill: {name}"}
        run = "python3 -P" if name.endswith(".py") else "sh"
        # args 按 shell 参数串解释，和 HatchOS VM 一样：能调技能的人本来就能直接跑命令
        return self.exec(cell, f"{run} ~/{self.SKILLS_DIR}/{name} {args}", timeout=timeout)

    # -- 留底：和文件在一起，不用开机 --
    def files_apart(self, cell: str) -> bool:
        return cell == "sandbox"   # 复制出来的机器用自己盘上的一份，不挂 R2，免得和主机器抢着写

    def files_area(self, cell: str) -> str:
        return self.AREA

    def checkpoint(self, cell: str, name: str = "") -> dict:
        return self.area.checkpoint(name)

    def list_checkpoints(self, cell: str) -> list[dict]:
        return self.area.checkpoints()

    def release_files(self, cell: str) -> None:
        """整个目录要换掉之前先让机器放开它，用着它的程序会停；下一条命令再挂上，那时要等换完才拿得到凭证。
        睡着的也要叫醒来放：它内存里可能还开着旧文件，醒来会写回去。"""
        state = self.state(cell)
        if state == "absent":
            return
        if state == "unknown":
            raise RuntimeError("查不到那台机器的状态，没有动它的文件")
        box = self._open(cell, 60)
        self._good_until.pop(self._id(box), None)
        self._root(box, f"[ ! -x {_FS_PATH} ] || {_FS_PATH} release")

    def restore(self, cell: str, checkpoint_id: str) -> dict:
        self.release_files(cell)
        return self.area.restore_checkpoint(checkpoint_id)
