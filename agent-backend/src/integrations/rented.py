"""租来的机器：外部服务（E2B、Sprites）上的一台。家目录 ~ 整个是持久的，机器里 /workspace 就是 ~/workspace，/skills 就是 ~/skills。

抽象停在服务给的接口上。每家只要接上这几样，别的都是同一套：
  _open(cell, 秒)       连上主机器，睡着的叫醒，没有就建。→ 这家自己认得的机器对象
  _id(box)              它的编号
  _make_ready(box)      跑东西之前：家目录在，不在就挂上
  _unsaved(box)         跑完之后：改动都存好了是空串，否则说清楚
  _root(box, 命令, 秒)  用 root 跑一句，出错就抛 → 输出
  _put(box, 路径, 内容) 用 root 写一个小文件
  _fetch(box, 路径)     取回整个文件 → 打开的文件
  _talk(box, argv, …)   用跑命令的账号跑一句，边跑边把 stdout 交出来 → (退出码, stderr)；连接断了抛 Cut
  _argv(box, 命令)      用户的命令 → argv
  _gone(box)            机器是不是真没了

命令由机器里的 services/runner/hatch_run.py 看着跑：连接断了接着听，要停也找它。
看和改文件由 services/runner/hatch_files.py 做，所以要机器醒着。
"""
import hashlib
import json
import logging
import pathlib
import re
import time
import uuid

from integrations.heard import Cut, Heard
from integrations.machine_files import MachineFiles
from integrations.provider import VMProvider, new_run_id

_log = logging.getLogger(__name__)
SERVICES = pathlib.Path(__file__).resolve().parents[3] / "services"
_SLACK_S = 15               # 让机器里先到时限
_REJOIN_S = 60              # 连接断了，命令到时限之后最多再试这么久
_ARG_MAX = 6000             # 参数再长就放进文件里给
NOT_READY = "hatch: home is not ready"
# 与 services/egressgate/app.py 的默认白名单同一份，测试守着
EGRESS_ALLOW = ("wttr.in,api.frankfurter.app,api.frankfurter.dev,huggingface.co,*.huggingface.co,"
                "pypi.org,files.pythonhosted.org,deb.debian.org,registry.npmjs.org")


def _tool(name: str) -> tuple[str, str]:
    """要放进机器的小程序：(放在哪, 内容)。改了就是新的一份，不和旧的混。"""
    text = (SERVICES / f"runner/{name}.py").read_text()
    return f"/usr/local/bin/{name.replace('_', '-')}-{hashlib.sha256(text.encode()).hexdigest()[:8]}", text


_RUN, _FILES = _tool("hatch_run"), _tool("hatch_files")


class NotStarted(RuntimeError):
    """机器没准备好（家目录不在、hatch-run 不在），命令没有跑。"""


def plain(exc: Exception) -> str:
    """服务的报错可能很长，只留头一句；里面不会有 key，它只放在请求头里。"""
    return (str(exc).strip() or type(exc).__name__).splitlines()[0][:200]


def guard(test: str) -> str:
    """家目录不在就不跑，免得写进机器自己的盘。"""
    return f"{test} || {{ echo '{NOT_READY}' >&2; exit 97; }}; cd /workspace && exec "


class RentedVM(VMProvider):
    USER = ""             # 机器里跑命令的账号
    renewable = False     # 能不能换一台新机器、文件还在。能的要有 renew(cell)
    FILES_WHERE = ""      # 文件存在哪，给人看的一句

    def __init__(self):
        self._has_tools: set[str] = set()   # 已经放好那两个小程序的机器
        self._replaced = False              # 上次那台在外面没了，现在这台是新建的，还没说过

    def _forget(self, box) -> None:
        """这台没了，下次重新找。"""
        self._has_tools.discard(self._id(box))

    def _not_ready(self) -> None:
        """记着的「准备好了」不算数，下次重新看。"""
        self._has_tools.clear()

    # -- 命令 --
    def exec(self, cell: str, cmd: str, session: str | None = None, timeout: int = 15,
             run_id: str = "", tell=None) -> dict:
        """session 不起作用：每条命令独立，cwd 和变量不保留。"""
        run_id = run_id or new_run_id()
        try:
            return self._exec_once(cell, cmd, timeout, run_id, tell)
        except NotStarted:   # 重新准备好再来
            self._not_ready()
            return self._exec_once(cell, cmd, timeout, run_id, tell)

    def _exec_once(self, cell: str, cmd: str, timeout: int, run_id: str, tell) -> dict:
        box = self._ready_box(cell, timeout)
        replaced, self._replaced = self._replaced, False
        r = self._command(box, cmd, timeout, run_id, tell)
        gone = bool(r.get("error")) and self._gone(box)
        unsaved = "" if gone else self._unsaved(box)
        if gone or unsaved and self._gone(box):
            r.update(error="机器在命令跑到一半时没了", timed_out=False, lost=True)
            self._forget(box)
        elif unsaved:
            r["error"] = "；".join(p for p in (r.get("error"), unsaved) if p)
        return {**r, "replaced": True} if replaced else r

    def _ready_box(self, cell: str, timeout: int):
        """醒着、家目录在、两个小程序也在的那台。"""
        box = self._open(cell, timeout)
        self._make_ready(box)
        if self._id(box) not in self._has_tools:
            for path, text in (_RUN, _FILES):
                if "no" in self._root(box, f"[ -x {path} ] || echo no"):
                    self._put(box, path, text)
                    self._root(box, f"chmod 755 {path}")
            self._has_tools.add(self._id(box))
        return box

    def _ask(self, box, argv: list[str], timeout: int, hear) -> None:
        """让机器里的小程序做事。机器没准备好就抛 NotStarted，那时什么都没做。"""
        code, err = self._talk(box, argv, timeout, hear)
        if code == 97 and NOT_READY in err or code == 127:   # 127：盘退回过以前，小程序不在了
            raise NotStarted(err.strip()[-200:])
        if code:
            raise RuntimeError(err.strip()[-200:] or f"exit {code}")

    def _command(self, box, cmd: str, timeout: int, run_id: str, tell) -> dict:
        """跑一条，听到它结束。连接断了就接着听，不重跑；机器没了、或一直连不上，就说没听到结果。"""
        argv, heard, t0 = self._argv(box, cmd), Heard(tell), time.monotonic()
        ask, problem = ["go", run_id, str(timeout), *argv], ""
        while not heard.end:
            try:
                self._ask(box, [_RUN[0], *ask], timeout + _SLACK_S, heard.feed)
                if not heard.end:
                    problem = "命令没跑起来"
                    break
            except NotStarted:
                raise
            except Cut as exc:
                problem = f"{plain(exc)}。命令可能跑过也可能没有，没有重跑"
                if heard.end or time.monotonic() - t0 > timeout + _REJOIN_S or self._gone(box):
                    break
                _log.warning("和 %s 的连接断了，接着听：%s", self.name, plain(exc))
                time.sleep(1)
                heard.reconnected()
                ask = ["hear", run_id, str(heard.at["out"]), str(heard.at["err"])]
            except RuntimeError as exc:
                problem = f"命令没跑起来：{plain(exc)}"
                break
        return heard.result(timeout, int((time.monotonic() - t0) * 1000), problem)

    def stop_command(self, cell: str, run_id: str) -> bool:
        if not self.is_up(cell):
            return False
        heard = Heard(None)
        self._ask(self._ready_box(cell, _SLACK_S), [_RUN[0], "stop", run_id], _SLACK_S, heard.feed)
        return (heard.end or {}).get("end") == "stopped"

    # -- 文件 --
    def files(self, cell: str) -> MachineFiles:
        return MachineFiles(lambda asked: self._files_do(cell, asked), lambda path: self._fetch(self._ready_box(cell, 60), path), self.FILES_WHERE)

    def _files_do(self, cell: str, asked: dict) -> str:
        try:
            return self._files_once(cell, asked)
        except NotStarted:
            self._not_ready()
            return self._files_once(cell, asked)

    def _files_once(self, cell: str, asked: dict) -> str:
        box, said, given = self._ready_box(cell, 60), [], json.dumps(asked, ensure_ascii=False)
        if len(given.encode()) > _ARG_MAX:
            letter = f"/tmp/hatch-{uuid.uuid4().hex}"
            self._put(box, letter, given)
            self._root(box, f"chown {self.USER} {letter}")
            given = "@" + letter
        self._ask(box, [_FILES[0], given], 60, said.append)
        unsaved = self._unsaved(box) if asked["op"] in ("write", "mkdir", "move", "delete") else ""
        if unsaved:
            _log.warning("%s 的文件改好了，%s", self.name, unsaved)
        return "".join(said).strip().split("\n")[-1]   # 前面可能有登录脚本的多嘴

    # -- 脚本型技能：~/skills 里的文件 --
    _SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

    def _check_skill_name(self, name: str) -> None:
        if not self._SKILL_NAME.fullmatch(name):
            raise ValueError("bad skill name")

    def skills(self, cell: str) -> list[dict]:
        return [{"name": i["name"], "bytes": i["size"]} for i in self.files(cell).list_dir("skills")["items"] if i["type"] == "file"]

    def save_skill(self, cell: str, name: str, content: str) -> dict:
        self._check_skill_name(name)
        self.files(cell).write(f"skills/{name}", content)
        return {"saved": name}

    def run_skill(self, cell: str, name: str, args: str = "", timeout: int = 15,
                  run_id: str = "", tell=None) -> dict:
        self._check_skill_name(name)
        have = {s["name"] for s in self.skills(cell)}
        name = name if name in have else name + ".py"
        if name not in have:
            return {"error": f"no such skill: {name}"}
        run = "python3 -P" if name.endswith(".py") else "sh"
        # args 按 shell 参数串解释，和 HatchOS VM 一样：能调技能的人本来就能直接跑命令
        return self.exec(cell, f"{run} /skills/{name} {args}", timeout=timeout, run_id=run_id, tell=tell)
