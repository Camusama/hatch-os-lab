"""R2 上的一棵文件树：一个文件一个对象，接口和 own_disk/files.py 的 Files 一样，所以共用同一套 HTTP。

机器醒着时把同一个目录挂成普通文件夹（services/r2mount，rclone）；页面和助手经这里直接读写 R2，不用开机器。
和本地盘不同的地方：
  - 文件夹是以 / 结尾的空对象；软链接是名字带 .rclonelink 的小文件，内容是指到哪。两样都照 rclone 的写法。
  - 改动带着「看到的是哪一版」（ETag）交给 R2 去比，中间被沙箱改过就不动，不靠本进程的锁。
  - 改名、删整个文件夹是一个一个对象做的，半途断了会停在一半，再做一次就能接着做完：先抄完再删，不会丢。
调用方拿着 self.lock 再调改动类的方法。
"""
import hashlib
import os
import threading
import time
from contextlib import closing, nullcontext

from rules import HASH_MAX, HIDDEN, READ_MAX, WRITE_MAX, refuse

LINK = ".rclonelink"
FOLDER = {"ContentType": "application/x-directory"}


def bucket_client():
    import boto3   # 只有这个服务要用
    from botocore.config import Config
    return boto3.client(
        "s3", endpoint_url=os.environ["R2_ENDPOINT"], region_name="auto",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(max_pool_connections=32, connect_timeout=5, read_timeout=30, retries={"max_attempts": 4, "mode": "standard"},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required"))


def _code(exc) -> int:
    return getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode", 0)


class Objects:
    """桶里一个前缀下面的对象。名字都相对这个前缀。"""

    def __init__(self, s3, bucket: str, prefix: str):
        assert prefix.endswith("/") and len(prefix) > 1, "前缀要以 / 结尾"
        self.s3, self.bucket, self.prefix = s3, bucket, prefix

    def head(self, name: str) -> dict | None:
        try:
            return self.s3.head_object(Bucket=self.bucket, Key=self.prefix + name)
        except Exception as exc:
            if _code(exc) == 404:
                return None
            raise

    def open(self, name: str, **more) -> dict | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=self.prefix + name, **more)
        except Exception as exc:
            if _code(exc) == 404:
                return None
            raise

    def put(self, name: str, data: bytes, etag: str | None = None, new: bool = False, **more) -> bool:
        """etag：现在还是这一版才写；new：还没有才写。对不上返回 False，没有写。"""
        only = {"IfNoneMatch": "*"} if new else {"IfMatch": etag} if etag else {}
        try:
            self.s3.put_object(Bucket=self.bucket, Key=self.prefix + name, Body=data, **only, **more)
            return True
        except Exception as exc:
            if only and _code(exc) in (404, 409, 412):
                return False
            raise

    def copy(self, name: str, to: "Objects", to_name: str, etag: str) -> bool:
        """在 R2 里面抄，内容不经过这里。源头已经不是 etag 那一版就不抄，返回 False。"""
        try:
            self.s3.copy_object(Bucket=to.bucket, Key=to.prefix + to_name, CopySourceIfMatch=etag,
                                CopySource={"Bucket": self.bucket, "Key": self.prefix + name})
            return True
        except Exception as exc:
            if _code(exc) in (404, 412):
                return False
            raise

    def delete(self, names) -> None:
        names = list(names)
        for i in range(0, len(names), 1000):
            r = self.s3.delete_objects(Bucket=self.bucket, Delete={
                "Quiet": True, "Objects": [{"Key": self.prefix + n} for n in names[i:i + 1000]]})
            if r.get("Errors"):
                raise RuntimeError(f"R2 有 {len(r['Errors'])} 个没删掉：{r['Errors'][0].get('Code')}")

    def under(self, name: str = "", shallow: bool = False, limit: int = 0) -> tuple[list[dict], list[str]]:
        """name 开头的对象，和（shallow 时）直接的下级文件夹。→ ([{name, size, etag, at}], [文件夹])"""
        found, folders, more = [], [], {}
        while True:
            page = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=self.prefix + name, **more,
                                           **({"Delimiter": "/"} if shallow else {}), **({"MaxKeys": limit} if limit else {}))
            found += [{"name": o["Key"][len(self.prefix):], "size": o["Size"], "etag": o["ETag"],
                       "at": o["LastModified"].timestamp()} for o in page.get("Contents", [])]
            folders += [p["Prefix"][len(self.prefix):] for p in page.get("CommonPrefixes", [])]
            if limit or not page.get("IsTruncated"):
                return found, folders
            more = {"ContinuationToken": page["NextContinuationToken"]}


class ObjectFiles:
    def __init__(self, objects: Objects, tops=()):
        """tops：只许动这几个顶层文件夹里面的东西，它们自己不能删、不能改名；空 = 根下面都行。"""
        self.objects, self.tops = objects, tuple(tops)
        self.lock = threading.RLock()
        self.changed_at = time.monotonic()   # 上次从这里改动是什么时候；刚起来时不知道，按刚改过算

    def reading(self):
        """看的时候不排队：每次都是一趟网络往返，排着队会越等越久。R2 上每个对象不是旧的就是新的，读不到半个。"""
        return nullcontext()

    # ---- 路径 ----
    @staticmethod
    def _clean(rel: str) -> str:
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if ".." in parts or any(ord(ch) < 32 for ch in rel):
            raise refuse(400, "path outside home")
        return "/".join(parts)

    def _entry(self, rel: str) -> str:
        name = self._clean(rel)
        parts = name.split("/")
        if not name or ".git" in parts or parts[0] in HIDDEN or len(name.encode()) > 800:
            raise refuse(400, "path not allowed")
        if self.tops and (parts[0] not in self.tops or len(parts) < 2):
            raise refuse(400, "path not allowed")
        return name

    def _kind(self, name: str) -> str | None:
        """file / link / dir，都不是返回 None。"""
        if self.objects.head(name):
            return "file"
        if self.objects.head(name + LINK):
            return "link"
        return "dir" if any(self.objects.under(name + "/", limit=1)[0]) else None

    # ---- 看 ----
    def list_dir(self, rel: str) -> dict:
        name = self._clean(rel)
        found, folders = self.objects.under(f"{name}/" if name else "", shallow=True)
        if name and not found and not folders:
            raise refuse(404, "not a directory")
        items = [{"name": f.rstrip("/").rsplit("/", 1)[-1], "type": "dir", "size": 0, "modified_at": 0} for f in folders]
        for o in found:
            leaf = o["name"].rsplit("/", 1)[-1]
            if leaf:   # 空的是这个文件夹自己
                link = leaf.endswith(LINK)
                items.append({"name": leaf.removesuffix(LINK) if link else leaf, "type": "link" if link else "file",
                              "size": o["size"], "modified_at": o["at"]})
        items = sorted((i for i in items if name or i["name"] not in HIDDEN), key=lambda i: i["name"])
        return {"path": rel, "items": items, "entries": [i["name"] + ("/" if i["type"] == "dir" else "") for i in items]}

    def open(self, rel: str) -> dict:
        """整份内容，流着给。→ {"ContentLength", "Body", "ETag", …}"""
        name = self._clean(rel)
        got = self.objects.open(name) if name else None
        if got is None:
            raise refuse(404, "not a file")
        return got

    def read(self, rel: str) -> dict:
        got = self.open(rel)
        size = got["ContentLength"]
        with closing(got["Body"]) as body:
            data = body.read(READ_MAX if size > HASH_MAX else None)
        head = data[:READ_MAX]
        truncated = size > len(head)
        try:
            text = head.decode("utf-8", "ignore" if truncated else "strict")
            binary = "\x00" in text
        except UnicodeDecodeError:
            text, binary = "", True
        return {"path": rel, "size": size, "modified_at": got["LastModified"].timestamp(),
                "sha256": None if size > HASH_MAX else hashlib.sha256(data).hexdigest(),
                "truncated": truncated, "binary": binary, "content": "" if binary else text}

    # ---- 改。都要拿着 self.lock ----
    def _touched(self):
        self.changed_at = time.monotonic()

    def check_writable(self, rel: str, content):
        if not isinstance(content, str) or len(content.encode()) > WRITE_MAX:
            raise refuse(400, "content too large or not text")
        self._entry(rel)

    def _parents(self, name: str):
        """上级文件夹都要在：里面的东西删光了，文件夹也还在。"""
        parts = name.split("/")[:-1]
        for n in range(1, len(parts) + 1):
            above = "/".join(parts[:n])
            if self.objects.head(above) or self.objects.head(above + LINK):
                raise refuse(409, "a parent is not a directory")
            self.objects.put(above + "/", b"", new=True, **FOLDER)

    def _seen(self, name: str, expected_sha256) -> str:
        """现在这一版的 ETag；和调用方看到的对不上就拒绝。"""
        got = self.objects.open(name)
        if got is None:
            raise refuse(409, "changed since you read it", current_sha256=None)
        h = hashlib.sha256()
        with closing(got["Body"]) as body:
            while part := body.read(1024 * 1024):
                h.update(part)
        if h.hexdigest() != expected_sha256:
            raise refuse(409, "changed since you read it", current_sha256=h.hexdigest())
        return got["ETag"]

    def write(self, rel: str, content: str, expected_sha256=None, must_be_new=False) -> dict:
        name, data = self._entry(rel), content.encode()
        kind = self._kind(name)
        if kind == "dir":
            raise refuse(409, "is a directory")
        if kind == "link" or must_be_new and kind:
            raise refuse(409, "already exists")
        etag = self._seen(name, expected_sha256) if expected_sha256 is not None else None
        self._parents(name)
        if not self.objects.put(name, data, etag=etag, new=must_be_new):
            raise refuse(409, "already exists" if must_be_new else "changed since you read it")
        self._touched()
        return {"path": rel, "sha256": hashlib.sha256(data).hexdigest()}

    def make_dir(self, rel: str) -> dict:
        name = self._entry(rel)
        if self._kind(name):
            raise refuse(409, "already exists")
        self._parents(name)
        self.objects.put(name + "/", b"", new=True, **FOLDER)
        self._touched()
        return {"path": rel}

    def _all_of(self, name: str, kind: str) -> list[dict]:
        if kind == "dir":
            return self.objects.under(name + "/")[0]
        name += LINK if kind == "link" else ""
        return [o for o in self.objects.under(name, limit=1)[0] if o["name"] == name]

    def move(self, rel: str, to: str) -> dict:
        source, target = self._entry(rel), self._entry(to)
        kind = self._kind(source)
        if not kind:
            raise refuse(404, "not found")
        if self._kind(target):
            raise refuse(409, "already exists")
        if target.startswith(source + "/"):
            raise refuse(400, "cannot move a folder into itself")
        self._parents(target)
        moving = self._all_of(source, kind)
        try:
            for o in moving:
                if not self.objects.copy(o["name"], self.objects, target + o["name"][len(source):], o["etag"]):
                    raise refuse(409, "changed since you read it")
        finally:
            self._touched()
        self.objects.delete(o["name"] for o in moving)
        return {"path": to}

    def delete(self, rel: str, expected_sha256=None, recursive=False) -> dict:
        name = self._entry(rel)
        kind = self._kind(name)
        if not kind:
            raise refuse(404, "not found")
        going = self._all_of(name, kind)
        if kind == "dir" and not recursive and any(o["name"] != name + "/" for o in going):
            raise refuse(409, "directory is not empty")
        if kind == "file" and expected_sha256 is not None:
            self._seen(name, expected_sha256)
        self.objects.delete(o["name"] for o in going)
        self._touched()
        return {"path": rel, "deleted": True}
