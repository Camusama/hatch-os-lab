"""HatchOS VM 家目录 ~ 的备份：一份就是桶里的一个 tar.gz，名字里有时间和内容的指纹。

~ 在虚拟机的数据盘上，不在 R2（为什么见 docs/muse-in-hatchos.md）。打包和解开归后端做，这里只管收、给、清旧的。
里面可能有登录文件，所以放在 home/ 下面：给机器挂载用的临时凭证只认 files/，读不到它。
"""
import re
import time

from objectfiles import Objects
from rules import refuse

KEEP = 2                          # 留最近几份
SIZE_MAX = 500 * 1024 * 1024      # 一份最大多少字节
_NAME = re.compile(r"(\d{13}-[0-9a-f]{64})\.tar\.gz")
_SHA = re.compile(r"[0-9a-f]{64}")


class _Exactly:
    """正好读这么多字节。对方半路断了就报错，免得把半份当成一份存下。"""

    def __init__(self, source, size: int):
        self._source, self._left = source, size

    def read(self, n: int = -1) -> bytes:
        if not self._left:
            return b""
        data = self._source.read(self._left if n < 0 else min(n, self._left))
        if not data:
            raise ConnectionError(f"备份没收全，还差 {self._left} 字节")
        self._left -= len(data)
        return data


class HomeBackups:
    def __init__(self, objects: Objects):
        self._objects = objects

    def all(self) -> list[dict]:
        """新的在前。"""
        found = [(m[1], o) for o in self._objects.under()[0] if (m := _NAME.fullmatch(o["name"]))]
        return [{"id": id_, "created_at": int(id_[:13]) / 1000, "sha256": id_[14:], "size_bytes": o["size"]}
                for id_, o in sorted(found, key=lambda f: f[0], reverse=True)]

    def save(self, source, size: int, sha256: str) -> dict:
        """存一份，再把多出来的旧的删掉。"""
        if not _SHA.fullmatch(sha256) or not 0 < size <= SIZE_MAX:
            raise refuse(400, "bad backup")
        id_ = f"{int(time.time() * 1000):013d}-{sha256}"
        self._objects.s3.upload_fileobj(_Exactly(source, size), self._objects.bucket, f"{self._objects.prefix}{id_}.tar.gz")
        self._objects.delete(f"{old['id']}.tar.gz" for old in self.all()[KEEP:])
        return {"id": id_, "size_bytes": size}

    def open(self, id_: str) -> dict:
        """R2 给的响应，调用方读完关掉。"""
        got = self._objects.open(f"{id_}.tar.gz") if _NAME.fullmatch(f"{id_}.tar.gz") else None
        if not got:
            raise refuse(404, "not found")
        return got


def with_home_backups(handler, backups: HomeBackups):
    """在一处文件的接口上，加上收、列、给备份这三个口。"""
    class Handler(handler):
        def do_PUT(self):
            self._answer(self.put, None)

        def put(self, path, _query):
            if path != "/home-backups":
                raise refuse(404, "unknown route")
            return 200, backups.save(self.rfile, int(self.headers.get("Content-Length") or 0), self.headers.get("X-Sha256", ""))

        def get(self, path, query):
            if path == "/home-backups":
                return 200, {"backups": backups.all()}
            if path.startswith("/home-backups/"):
                return self._send_object(backups.open(path.split("/")[2]))
            return super().get(path, query)
    return Handler
