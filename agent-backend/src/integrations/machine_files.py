"""机器里的文件（三端都是）：增删改查和 files_client.Area 一样用，只是要先叫醒机器。

干活的是机器里的 services/runner/hatch_files.py，回的样子、错误都和 R2 那边的文件服务一致。
没有自动留版本：要退回去靠整台的留底（VMProvider.checkpoint）。
"""
import json
from collections.abc import Callable
from typing import BinaryIO

from integrations.r2.files_client import Conflict, FilesError


CHANGES = ("write", "mkdir", "move", "delete")   # 会改动文件的那几样


class MachineFiles:
    keeps_versions = False

    def __init__(self, ask: Callable[[dict], str], fetch: Callable[[str], BinaryIO], where: str):
        """ask(要做的事) → 机器里那个程序说的一行 JSON；fetch(机器里的真实路径) → 打开的整个文件。"""
        self._ask, self._fetch, self._where = ask, fetch, where

    def where(self) -> str:
        return self._where

    def _do(self, op: str, path: str, **more) -> dict:
        try:
            answer = json.loads(self._ask({"op": op, "path": path, **more}))
        except (RuntimeError, OSError, ValueError) as exc:
            raise FilesError(502, f"机器没有应答：{str(exc)[:200]}") from exc
        code = answer.pop("code")
        if code != 200:
            raise (Conflict if code == 409 else FilesError)(code, answer["error"])
        return answer

    def list_dir(self, path: str = "") -> dict:
        return self._do("list", path)

    def read(self, path: str) -> dict:
        return self._do("file", path)

    def raw(self, path: str) -> BinaryIO:
        """整个文件，原样。调用方读完关掉。"""
        return self._fetch(self._do("stat", path)["at"])

    def write(self, path: str, content: str, expected: str | None = None, new: bool = False) -> dict:
        return self._do("write", path, content=content, expected_sha256=expected, must_be_new=new)

    def make_dir(self, path: str) -> dict:
        return self._do("mkdir", path)

    def move(self, path: str, to: str) -> dict:
        return self._do("move", path, to=to)

    def delete(self, path: str, expected: str | None = None, recursive: bool = False) -> dict:
        return self._do("delete", path, expected_sha256=expected, recursive=recursive)

    def skills(self) -> list[dict]:
        """脚本型技能：~/skills 里的文件。"""
        return [{"name": i["name"], "bytes": i["size"]} for i in self.list_dir("skills")["items"] if i["type"] == "file"]

    def since(self, moment: float) -> list[str]:
        """moment 之后改过的文件，机器里的完整路径。"""
        return self._do("since", "", moment=moment)["files"]
