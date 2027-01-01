#!/usr/bin/env -S python3 -I
"""在机器里看和改文件：页面和助手的增删改查，文件在机器盘上的都经这里。用跑命令的那个账号跑，一次一件。

  hatch-files <JSON>        {"op": list / file / stat / write / mkdir / move / delete / since, "path": …}
  hatch-files @<文件>       内容长的放在文件里，读完就删
  hatch-files -             从标准输入给

回一行 JSON，样子、错误和 R2 那边的文件服务（services/fileserver/filesapi.py）一样：{"code": 状态码, …}。
只许动家目录里的 workspace/ 和 skills/：~ 里别的东西有登录文件，不给页面看。
改动可以带「我看到的是哪一版」（expected_sha256）或「我以为还没有」（must_be_new），对不上就不动，回 409。
"""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

READ_MAX = 512 * 1024        # 这几个数和 services/fileserver/rules.py 一致，测试守着
WRITE_MAX = 256 * 1024
HASH_MAX = 64 * 1024 * 1024
TOPS = ("workspace", "skills")
CACHES = {".git", ".hfcache", ".cache", "node_modules", "__pycache__", ".venv", "venv", ".outputs"}
OURS = ".hatch"             # 系统自己记账用的，不算用户改的
SINCE_MAX = 500


class Refused(Exception):
    def __init__(self, code, error, **more):
        super().__init__(error)
        self.answer = {"code": code, "error": error, **more}


def sha256_of(path):
    """文件内容的哈希；没有这个文件或太大是 None。"""
    if not path.is_file() or path.stat().st_size > HASH_MAX:
        return None
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Files:
    def __init__(self, root):
        self.root = Path(root).resolve()

    # ---- 路径 ----
    def _inside(self, rel):
        path = (self.root / rel.strip("/")).resolve() if "\0" not in rel else None
        if path is None or path != self.root and not any(path.is_relative_to(self.root / top) for top in TOPS):
            raise Refused(400, "path outside home")
        return path

    def _entry(self, rel):
        """要改动的那一条本身：最后一段不跟软链接走，删的是链接，不是它指的东西。"""
        parts = Path(rel.strip("/")).parts
        if len(parts) < 2 or parts[0] not in TOPS or ".." in parts or ".git" in parts:
            raise Refused(400, "path not allowed")
        return self._inside("/".join(parts[:-1])) / parts[-1]

    # ---- 看 ----
    def list(self, path="", **_):
        at = self._inside(path)
        if not at.is_dir():
            raise Refused(404, "not a directory")
        items = [self._describe(e) for e in sorted(at.iterdir()) if at != self.root or e.name in TOPS]
        return {"path": path, "items": items, "entries": [i["name"] + ("/" if i["type"] == "dir" else "") for i in items]}

    @staticmethod
    def _describe(entry):
        info = entry.lstat()
        kind = "link" if entry.is_symlink() else "dir" if entry.is_dir() else "file" if entry.is_file() else "other"
        return {"name": entry.name, "type": kind, "size": info.st_size, "modified_at": info.st_mtime}

    def _file(self, rel):
        path = self._inside(rel)
        if not path.is_file():
            raise Refused(404, "not a file")
        return path

    def stat(self, path, **_):
        """要整个下载时先问：真实位置和多大。"""
        at = self._file(path)
        return {"at": str(at), "size": at.stat().st_size}

    def file(self, path, **_):
        """内容和它是哪一版。不是文本的、太长的都写明，这两种不能在页面上改。"""
        at = self._file(path)
        info = at.stat()
        with open(at, "rb") as f:
            head = f.read(READ_MAX)
        truncated = info.st_size > len(head)
        try:
            text = head.decode("utf-8", "ignore" if truncated else "strict")
            binary = "\0" in text
        except UnicodeDecodeError:
            text, binary = "", True
        return {"path": path, "size": info.st_size, "modified_at": info.st_mtime, "sha256": sha256_of(at),
                "truncated": truncated, "binary": binary, "content": "" if binary else text}

    def since(self, moment, **_):
        """moment（秒）之后改过的文件，缓存不算。断了之后对「已经存好哪些」用。"""
        found = []
        for top in TOPS:
            for here, folders, names in os.walk(self.root / top):
                folders[:] = [f for f in folders if f not in CACHES and f != OURS]
                for name in names:
                    path = Path(here, name)
                    if path.lstat().st_mtime >= moment:
                        found.append("/" + str(path.relative_to(self.root)))
                if len(found) >= SINCE_MAX:
                    return {"files": sorted(found)}
        return {"files": sorted(found)}

    # ---- 改 ----
    def write(self, path, content, expected_sha256=None, must_be_new=False, **_):
        if not isinstance(content, str) or len(content.encode()) > WRITE_MAX:
            raise Refused(400, "content too large or not text")
        at = self._entry(path)
        at = self._inside(path) if at.is_symlink() else at
        if at.is_dir():
            raise Refused(409, "is a directory")
        self._unchanged(at, expected_sha256, must_be_new)
        try:
            at.parent.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError):
            raise Refused(409, "a parent is not a directory") from None
        mode = at.stat().st_mode & 0o777 if at.exists() else 0o644
        draft = at.with_name(f".{at.name[:80]}.{os.urandom(4).hex()}.hatch-tmp")
        try:
            draft.write_text(content, encoding="utf-8", newline="")
            draft.chmod(mode)
            draft.replace(at)
        finally:
            draft.unlink(missing_ok=True)
        return {"path": path, "sha256": hashlib.sha256(content.encode()).hexdigest()}

    @staticmethod
    def _unchanged(at, expected_sha256, must_be_new=False):
        if must_be_new and (at.exists() or at.is_symlink()):
            raise Refused(409, "already exists")
        if expected_sha256 is not None and sha256_of(at) != expected_sha256:
            raise Refused(409, "changed since you read it", current_sha256=sha256_of(at))

    def mkdir(self, path, **_):
        at = self._entry(path)
        if at.exists() or at.is_symlink():
            raise Refused(409, "already exists")
        at.mkdir(parents=True)
        return {"path": path}

    def move(self, path, to, **_):
        """改名或挪地方。那边已经有东西就不动，绝不盖掉。"""
        source, target = self._entry(path), self._entry(to)
        if not source.exists() and not source.is_symlink():
            raise Refused(404, "not found")
        if target.exists() or target.is_symlink():
            raise Refused(409, "already exists")
        if source in target.parents:
            raise Refused(400, "cannot move a folder into itself")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        return {"path": to}

    def delete(self, path, expected_sha256=None, recursive=False, **_):
        """非空的文件夹要写明 recursive 才删。"""
        at = self._entry(path)
        if at.is_symlink() or at.is_file():
            if not at.is_symlink():
                self._unchanged(at, expected_sha256)
            at.unlink()
        elif at.is_dir():
            if any(at.iterdir()) and not recursive:
                raise Refused(409, "directory is not empty")
            shutil.rmtree(at)
        else:
            raise Refused(404, "not found")
        return {"path": path, "deleted": True}


OPS = ("list", "file", "stat", "since", "write", "mkdir", "move", "delete")


def main(given):
    if given.startswith("@"):
        letter = Path(given[1:])
        given = letter.read_text()
        letter.unlink()
    asked = json.loads(sys.stdin.read() if given == "-" else given)
    try:
        if asked.get("op") not in OPS:
            raise Refused(404, "unknown route")
        answer = {"code": 200, **getattr(Files(Path.home()), asked.pop("op"))(**asked)}
    except Refused as refused:
        answer = refused.answer
    except OSError as problem:
        answer = {"code": 500, "error": f"{type(problem).__name__}: {problem.strerror}"}
    print(json.dumps(answer, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1])
