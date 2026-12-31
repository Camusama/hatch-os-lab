"""听租来的机器里那条命令说话：services/runner/hatch_run.py 每行一个 JSON，这里攒成结果。

连接会断，命令不会：at 记着每一路听到第几个字节，重新连上从那里接着听。
"""
import json
from collections.abc import Callable

from integrations.provider import STOPPED

MAX_OUTPUT = 8000   # 每路最多给回多少字，三种机器一致


class Cut(RuntimeError):
    """和机器的连接断了，或者没等到它说完。命令可能还在跑。"""


class Heard:
    def __init__(self, tell: Callable[[str], None] | None):
        self.at = {"out": 0, "err": 0}
        self.end: dict | None = None
        self._said = {"out": "", "err": ""}
        self._tell = tell or (lambda text: None)
        self._half = ""

    def feed(self, text: str) -> None:
        """收一段，不一定正好是整行。"""
        *lines, self._half = (self._half + text).split("\n")
        for line in lines:
            self._line(line)

    def reconnected(self) -> None:
        self._half = ""   # 断在半行，那一行会整个重说

    def _line(self, line: str) -> None:
        try:
            said = json.loads(line)
        except ValueError:
            return   # 登录脚本之类的多嘴，不是它说的
        if not isinstance(said, dict):
            return
        if "end" in said:
            self.end = said
        for name in self.at:
            if name in said:
                self._said[name] += said[name]
                self.at[name] = said["at"]
                self._tell(said[name])

    def result(self, timeout: int, ms: int, problem: str = "") -> dict:
        """exec 要的那个字典。problem：没听到结局时，为什么。"""
        end = self.end or {}
        why = {"exit": "", "timeout": f"timeout after {timeout}s", "stopped": STOPPED,
               "unknown": "连接断在命令送到之前，命令没有跑",
               "lost": "看着这条命令的程序没了，跑完没有不知道，没有重跑"}.get(end.get("end"), problem)
        out, err = (self._said[name][:MAX_OUTPUT] for name in ("out", "err"))
        return {"exit": end.get("code"), "stdout": out, "stderr": err, "output": out + err, "ms": ms,
                "timed_out": end.get("end") == "timeout",
                "truncated": bool(end.get("cut")) or any(len(text) > MAX_OUTPUT for text in self._said.values()),
                **({"error": why} if why else {})}
