"""一棵文件树上的增删改查。家目录和沙箱的文件各有一个实例，规矩相同。

调用方拿着 self.lock 再调改动类的方法；路径一律是相对根的，跑到外面的拒绝。
改动可以带「我看到的是哪一版」（expected_sha256）或「我以为还没有」（must_be_new），对不上就不动，回 409。
"""
import hashlib
import os
import shutil
import threading
from pathlib import Path

READ_MAX = 512 * 1024        # 字节；再长只回前面这些，并写明 truncated
WRITE_MAX = 256 * 1024       # 字节；再长拒收
HASH_MAX = 64 * 1024 * 1024  # 再大的不算哈希，也就不能带哈希改
HIDDEN = {"lost+found", ".vm-alive"}   # 文件系统自己的和早先的心跳，不是用户的文件


class Refused(Exception):
    """现在不能做，code 与 obj 就是要回给调用方的响应。"""

    def __init__(self, code, obj):
        super().__init__(obj["error"])
        self.code, self.obj = code, obj


def refuse(code, error, **more):
    return Refused(code, {"error": error, **more})


def sha256_of(path: Path) -> str | None:
    """文件内容的哈希；没有这个文件或太大是 None。"""
    if not path.is_file() or path.stat().st_size > HASH_MAX:
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class Files:
    def __init__(self, root, mounted, tops=()):
        """tops：只许动这几个顶层目录里面的东西，它们自己不能删、不能改名；空 = 根下面都行。"""
        self.root, self.mounted, self.tops = Path(root), mounted, tuple(tops)
        self.lock = threading.Lock()   # 收写、读、打包、恢复都拿着它做

    def reading(self):
        return self.lock

    # ---- 路径 ----
    def path(self, rel: str) -> Path | None:
        """相对路径 → 绝对路径；跑到外面的返回 None。"""
        if "\x00" in rel:
            return None
        path = (self.root / rel).resolve()
        if path != self.root and self.root not in path.parents:
            return None
        inside = path.relative_to(self.root).parts
        return path if not self.tops or not inside or inside[0] in self.tops else None

    def _look_at(self, rel: str) -> Path:
        path = self.path(rel)
        if path is None:
            raise refuse(400, "path outside home")
        return path

    def _entry(self, rel: str) -> Path:
        """要改动的那一条本身：最后一段不跟软链接走，删的是链接，不是它指的东西。"""
        self.require_mounted()
        rel = rel.strip("/")
        parts = Path(rel).parts
        parent = self.path(str(Path(rel).parent)) if parts else None
        if parent is None or ".." in parts or ".git" in parts or parts[0] in HIDDEN:
            raise refuse(400, "path not allowed")
        if self.tops and (parts[0] not in self.tops or len(parts) < 2):
            raise refuse(400, "path not allowed")
        return parent / parts[-1]

    def require_mounted(self):
        """盘没挂上时只剩一个空目录：打包会得到空的，写会写进容器层。"""
        if not self.mounted():
            raise refuse(503, "home volume is not mounted")

    # ---- 看 ----
    def list_dir(self, rel: str) -> dict:
        path = self._look_at(rel)
        if not path.is_dir():
            raise refuse(404, "not a directory")
        items = [self._describe(e) for e in sorted(path.iterdir(), key=lambda e: e.name)
                 if e.name not in HIDDEN and (path != self.root or not self.tops or e.name in self.tops)]
        return {"path": rel, "items": items,
                "entries": [i["name"] + ("/" if i["type"] == "dir" else "") for i in items]}

    @staticmethod
    def _describe(entry: Path) -> dict:
        info = entry.lstat()
        kind = "link" if entry.is_symlink() else "dir" if entry.is_dir() else "file" if entry.is_file() else "other"
        return {"name": entry.name, "type": kind, "size": info.st_size, "modified_at": info.st_mtime}

    def file(self, rel: str) -> Path:
        path = self._look_at(rel)
        if not path.is_file():
            raise refuse(404, "not a file")
        return path

    def read(self, rel: str) -> dict:
        """内容和它是哪一版。不是文本的、太长的都写明，这两种不能在页面上改。"""
        path = self.file(rel)
        info = path.stat()
        with open(path, "rb") as f:
            head = f.read(READ_MAX)
        truncated = info.st_size > len(head)
        try:
            text = head.decode("utf-8", "ignore" if truncated else "strict")
            binary = "\x00" in text
        except UnicodeDecodeError:
            binary = True
        return {"path": rel, "size": info.st_size, "modified_at": info.st_mtime, "sha256": sha256_of(path),
                "truncated": truncated, "binary": binary, "content": "" if binary else text}

    # ---- 改。都要拿着 self.lock ----
    def check_writable(self, rel: str, content):
        if not isinstance(content, str) or len(content.encode()) > WRITE_MAX:
            raise refuse(400, "content too large or not text")
        self._entry_or_unmounted(rel)

    def _entry_or_unmounted(self, rel: str):
        """只查路径许不许，不管盘挂没挂上：家目录没挂上时写入先排队。"""
        try:
            self._entry(rel)
        except Refused as e:
            if e.code != 503:
                raise

    def write(self, rel: str, content: str, expected_sha256=None, must_be_new=False) -> dict:
        path = self._entry(rel)
        if path.is_symlink():
            path = self._look_at(rel)
        if path.is_dir():
            raise refuse(409, "is a directory")
        self._unchanged(path, expected_sha256, must_be_new)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError):
            raise refuse(409, "a parent is not a directory") from None
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
        tmp = path.with_name(f".{path.name[:80]}.{os.urandom(4).hex()}.staged-tmp")
        try:
            tmp.write_text(content, encoding="utf-8", newline="")
            tmp.chmod(mode)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return {"path": rel, "sha256": hashlib.sha256(content.encode()).hexdigest()}

    @staticmethod
    def _unchanged(path: Path, expected_sha256, must_be_new):
        if must_be_new and path.exists():
            raise refuse(409, "already exists")
        if expected_sha256 is not None:
            current = sha256_of(path)
            if current != expected_sha256:
                raise refuse(409, "changed since you read it", current_sha256=current)

    def make_dir(self, rel: str) -> dict:
        path = self._entry(rel)
        if path.exists() or path.is_symlink():
            raise refuse(409, "already exists")
        path.mkdir(parents=True)
        return {"path": rel}

    def move(self, rel: str, to: str) -> dict:
        """改名或挪地方。那边已经有东西就不动，绝不盖掉。"""
        source, target = self._entry(rel), self._entry(to)
        if not source.exists() and not source.is_symlink():
            raise refuse(404, "not found")
        if target.exists() or target.is_symlink():
            raise refuse(409, "already exists")
        if source in target.parents:
            raise refuse(400, "cannot move a folder into itself")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        return {"path": to}

    def delete(self, rel: str, expected_sha256=None, recursive=False) -> dict:
        """非空的文件夹要写明 recursive 才删。"""
        path = self._entry(rel)
        if path.is_symlink() or path.is_file():
            if not path.is_symlink():
                self._unchanged(path, expected_sha256, False)
            path.unlink()
        elif path.is_dir():
            if any(path.iterdir()) and not recursive:
                raise refuse(409, "directory is not empty")
            shutil.rmtree(path)
        else:
            raise refuse(404, "not found")
        return {"path": rel, "deleted": True}
