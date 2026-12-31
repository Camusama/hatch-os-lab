"""四处文件的增删改查：你的文件（home），HatchOS VM（sandbox）、E2B（microvm）、Sprites（cloud）各自的文件，都在 R2。
都经文件服务（services/fileserver/r2api.py）直接读写 R2，不经过机器，机器睡着也照样用，不会叫醒它们。

改动要带「我看到的是哪一版」（expected）或「我以为还没有」（new）；对不上就不动，抛 Conflict。
"""
import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from integrations.r2 import home_client

_SAYS = {"not a file": "没有这个文件", "not a directory": "没有这个文件夹", "not found": "没有这个文件",
         "path not allowed": "这个位置不能改", "path outside home": "这个位置在允许的范围外面",
         "already exists": "那里已经有同名的了", "changed since you read it": "这个文件在你看过之后又被改过",
         "directory is not empty": "文件夹里还有东西", "is a directory": "那里是一个文件夹",
         "a parent is not a directory": "上一级不是文件夹",
         "cannot move a folder into itself": "不能把文件夹挪进它自己里面",
         "content too large or not text": "内容太长（最多 256 KB）或不是文本",
         "version is incomplete": "那一版缺了内容，退不回去"}


class FilesError(Exception):
    """没做成，消息是能直接给人看的一句话。code 是 HTTP 状态码，连不上是 502。"""

    def __init__(self, code: int, error: str):
        self.code, self.error = code, error
        super().__init__(_SAYS.get(error, error))


class Conflict(FilesError):
    """东西和调用方以为的不一样，没有动它。"""


class Area:
    def __init__(self, url):
        self._url = url

    def url(self) -> str:
        return self._url().rstrip("/")

    def _open(self, path: str, body: dict | None, timeout: float, upload=None, headers: dict | None = None):
        """body 是要发的 JSON；upload 是要原样传上去的文件（用 PUT）。"""
        data = upload or (None if body is None else json.dumps(body).encode())
        req = urllib.request.Request(self.url() + path, data=data, method="PUT" if upload else None,
                                     headers={"Content-Type": "application/json", **(headers or {}),
                                              "X-Home-Token": os.environ.get("HOME_API_TOKEN", "")})
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            try:
                error = json.loads(e.read())["error"]
            except (ValueError, KeyError, TypeError):
                error = f"文件服务报错 HTTP {e.code}"
            raise (Conflict if e.code == 409 else FilesError)(e.code, error) from None
        except OSError as e:
            raise FilesError(502, f"文件服务没有应答：{e}") from e

    def call(self, path: str, body: dict | None = None, timeout: float = 15, **more) -> dict:
        try:
            with self._open(path, body, timeout, **more) as r:
                return json.loads(r.read())
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise FilesError(502, f"文件服务没有应答：{e}") from e

    def _at(self, op: str, path: str) -> dict:
        return self.call(f"/{op}?path={urllib.parse.quote(path)}")

    def where(self) -> str:
        """在 R2 的哪个位置，给人看的。"""
        at = self.call("/where", timeout=5)
        return f"{at['bucket']} / {at['prefix']}"

    # ---- 增删改查 ----
    def list_dir(self, path: str = "") -> dict:
        return self._at("list", path)

    def read(self, path: str) -> dict:
        return self._at("file", path)

    def raw(self, path: str):
        """整个文件，原样。返回打开的响应，调用方读完关掉。"""
        return self._open(f"/raw?path={urllib.parse.quote(path)}", None, 60)

    def write(self, path: str, content: str, expected: str | None = None, new: bool = False) -> dict:
        return self.call("/write", {"path": path, "content": content, "expected_sha256": expected, "must_be_new": new})

    def make_dir(self, path: str) -> dict:
        return self.call("/mkdir", {"path": path})

    def move(self, path: str, to: str) -> dict:
        return self.call("/move", {"path": path, "to": to})

    def delete(self, path: str, expected: str | None = None, recursive: bool = False) -> dict:
        return self.call("/delete", {"path": path, "expected_sha256": expected, "recursive": recursive}, timeout=60)

    # ---- 历史版本：整棵记一版，没变过不多记 ----
    def versions(self) -> list[dict]:
        return self.call("/versions")["versions"]

    def capture(self, label: str) -> dict:
        return self.call("/versions", {"label": label}, timeout=60)

    def compare(self, version_id: str) -> dict:
        return self.call(f"/versions/{_id(version_id)}", timeout=60)

    def restore_version(self, version_id: str) -> dict:
        return self.call(f"/versions/{_id(version_id)}/restore", {}, timeout=120)

    # ---- 留底：整包另存，不会自己清掉 ----
    def checkpoints(self) -> list[dict]:
        return self.call("/checkpoints", timeout=60)["checkpoints"]

    def checkpoint(self, name: str) -> dict:
        return self.call("/checkpoints", {"name": name}, timeout=140)

    def restore_checkpoint(self, checkpoint_id: str) -> dict:
        return self.call(f"/checkpoints/{_id(checkpoint_id)}/restore", {}, timeout=140)

    def checkpoint_archive(self, checkpoint_id: str) -> bytes:
        with self._open(f"/checkpoints/{_id(checkpoint_id)}/archive", None, 60) as r:
            return r.read()


class MountedArea(Area):
    """会挂进机器的那几处：机器凭一份临时凭证挂上它。"""

    def mount(self, ttl_s: int) -> dict:
        """只能读写这个目录、到点作废的凭证。正在整个换版本时要等换完。"""
        return self.call("/mount", {"ttl_s": ttl_s}, timeout=60)

    def changed_ago(self) -> float:
        """页面或助手上次直接改这个目录是几秒前。"""
        return self.call("/changed", timeout=5)["seconds_ago"]


class HatchOSArea(MountedArea):
    """HatchOS VM 那处还多一样：它的家目录 ~ 在自己的盘上，每天打个包存过来。"""

    def home_backups(self) -> list[dict]:
        """新的在前：{id, created_at, sha256, size_bytes}。"""
        return self.call("/home-backups", timeout=30)["backups"]

    def save_home_backup(self, package, size: int, sha256: str) -> dict:
        """package 是打开的文件，从头读起。"""
        return self.call("/home-backups", timeout=1800, upload=package,
                         headers={"Content-Length": str(size), "X-Sha256": sha256, "Content-Type": "application/gzip"})

    def home_backup(self, backup_id: str):
        """那一份的内容。返回打开的响应，调用方读完关掉。"""
        return self._open(f"/home-backups/{_id(backup_id)}", None, 300)


def _id(raw: str) -> str:
    return urllib.parse.quote(raw, safe="")


home = Area(home_client.url)
sandbox = HatchOSArea(lambda: os.environ.get("SANDBOX_FILES_URL", "http://localhost:18084"))
microvm = MountedArea(lambda: os.environ.get("MICROVM_FILES_URL", "http://localhost:18085"))
cloud = MountedArea(lambda: os.environ.get("CLOUD_FILES_URL", "http://localhost:18086"))
AREAS = {"home": home, "sandbox": sandbox, "microvm": microvm, "cloud": cloud}
