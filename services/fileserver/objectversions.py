"""R2 目录的历史版本：每一版记下「哪个名字是哪份内容」，内容按 ETag 只存一份，在 R2 里面抄，不经过这里。

规矩和 versions.py（本地盘那份）一样：没变就不另记，只留最近一批，退回之前先记一版；另外可以「留底」，留底的不会自己清掉。
存在机器的临时凭证够不到的地方（r2api.py）。特别大的文件和缓存类的文件夹不记，退回时也不动它们，版本里写明有哪些。
调用方拿着这棵树的锁。
"""
import io
import json
import os
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from files import refuse
from objectfiles import FOLDER, LINK, ObjectFiles, Objects
from versions import CACHES, ID_OK, KEEP, TREE_MAX

FILE_MAX = 200 * 1024 * 1024 - 1   # rclone 从 200 MiB 起分段上传，那种 ETag 抄一遍会变，认不出是同一份


class ObjectVersions:
    def __init__(self, files: ObjectFiles, store: Objects):
        self.files, self.store = files, store

    # ---- 记 ----
    def capture(self, label: str = "", keep: bool = False) -> dict:
        ids = self._ids()
        last = self._load(ids[0]) if ids else {"tree": {}}
        tree, skipped, sizes = self._scan()
        if ids and not keep and tree == last["tree"]:
            return {**self._public(last), "unchanged": True}
        have = {o["name"].removeprefix("blobs/") for o in self.store.under("blobs/")[0]}
        new = {etag: name for name, etag in tree.items() if etag and _blob(etag) not in have}   # 内容一样的只抄一份
        with ThreadPoolExecutor(16) as pool:
            copied = dict(zip(new, pool.map(lambda etag: self.files.objects.copy(new[etag], self.store, f"blobs/{_blob(etag)}", etag), new)))
        for name in [n for n, etag in tree.items() if copied.get(etag) is False]:   # 列出来之后被正在跑的命令改了
            del tree[name]
            skipped.append(name)
        number = max(int(time.time() * 1000), int(ids[0].split("-")[0]) + 1 if ids else 0)
        version = {"id": f"{number}-{os.urandom(3).hex()}", "created_at": time.time(), "label": str(label)[:200], "kept": keep,
                   "files": sum(bool(e) for e in tree.values()), "size_bytes": sum(sizes.get(n, 0) for n in tree),
                   "skipped": skipped, "tree": tree}
        self.store.put(f"{'kept' if keep else 'auto'}/{version['id']}.json", json.dumps(version, ensure_ascii=False).encode())
        self._prune()
        return {**self._public(version), "unchanged": False}

    def _scan(self) -> tuple[dict, list[str], dict]:
        """→ ({名字: ETag，文件夹是空串}, 没记的, {名字: 大小})"""
        tree, skipped, sizes = {}, set(), {}
        for o in self.files.objects.under()[0]:
            parts = o["name"].split("/")
            cache = next((n for n, p in enumerate(parts[:-1]) if p in CACHES), None)
            if cache is not None:
                skipped.add("/".join(parts[:cache + 1]))
            elif o["size"] > FILE_MAX:
                skipped.add(o["name"])
            elif o["name"]:
                tree[o["name"]] = "" if o["name"].endswith("/") else o["etag"]
                sizes[o["name"]] = o["size"]
            if len(tree) > TREE_MAX:
                raise refuse(413, f"more than {TREE_MAX} files, version not recorded")
        return tree, sorted(skipped), sizes

    # ---- 看 ----
    def all(self, kept_only: bool = False) -> list[dict]:
        return [self._public(v) for v in self._load_all(self._ids("kept/" if kept_only else ""))]

    def _load_all(self, ids: list[str]) -> list[dict]:
        """一个一个读要很久：每个都是一次往返。"""
        with ThreadPoolExecutor(16) as pool:
            return list(pool.map(self._load, ids))

    def _names(self, under: str = "") -> dict[str, str]:
        found = [o["name"] for part in ([under] if under else ["auto/", "kept/"]) for o in self.store.under(part)[0]]
        names = {n.rsplit("/", 1)[1].removesuffix(".json"): n for n in found}
        return {i: n for i, n in names.items() if ID_OK.fullmatch(i)}

    def _ids(self, under: str = "") -> list[str]:
        """新的在前。"""
        return sorted(self._names(under), reverse=True)

    def _load(self, version_id: str) -> dict:
        for part in ("auto", "kept") if ID_OK.fullmatch(version_id) else ():
            got = self.store.open(f"{part}/{version_id}.json")
            if got:
                return json.loads(got["Body"].read())
        raise refuse(404, f"no such version: {version_id}")

    @staticmethod
    def _public(version: dict) -> dict:
        return {k: version[k] for k in ("id", "created_at", "label", "files", "size_bytes", "skipped", "kept") if k in version}

    def compare(self, version_id: str) -> dict:
        return self._difference(self._load(version_id)["tree"], self._scan()[0])

    @staticmethod
    def _difference(old: dict, now: dict) -> dict:
        a, b = ({k: e for k, e in tree.items() if e} for tree in (old, now))
        return {"changed": sorted(k for k in a if k in b and a[k] != b[k]),
                "back": sorted(k for k in a if k not in b), "gone": sorted(k for k in b if k not in a)}

    def archive(self, version_id: str) -> bytes:
        """那一版打成 tar.gz，顶层就是这棵树的顶层。"""
        tree, out = self._load(version_id)["tree"], io.BytesIO()
        names = sorted(tree)
        with ThreadPoolExecutor(16) as pool, tarfile.open(fileobj=out, mode="w:gz") as tar:
            for name, data in zip(names, pool.map(lambda n: self._blob_of(tree[n]), names)):
                info = tarfile.TarInfo(name.removesuffix(LINK).rstrip("/"))
                info.mode, info.mtime = 0o755, int(time.time())
                if name.endswith("/"):
                    info.type = tarfile.DIRTYPE
                elif name.endswith(LINK):
                    info.type, info.linkname = tarfile.SYMTYPE, data.decode()
                else:
                    info.size = len(data)
                tar.addfile(info, io.BytesIO(data) if info.isreg() else None)
        return out.getvalue()

    def _blob_of(self, etag: str) -> bytes:
        if not etag:
            return b""
        got = self.store.open(f"blobs/{_blob(etag)}")
        if got is None:
            raise refuse(500, "version is incomplete")
        with closing(got["Body"]) as body:
            return body.read()

    # ---- 退回 ----
    def restore(self, version_id: str) -> dict:
        """整个目录退回那一版。先把要的都抄回来再删多出来的，半途断了再退一次就齐。调用方先让沙箱睡下。"""
        self._load(version_id)
        before = self.capture("退回之前")
        version = self._load(version_id)
        old, now = version["tree"], self._scan()[0]
        blobs = {o["name"]: o["etag"] for o in self.store.under("blobs/")[0]}
        lost = [n for n, e in old.items() if e and f"blobs/{_blob(e)}" not in blobs]
        if lost:
            raise refuse(500, f"version is incomplete: {lost[0]}")
        try:
            for name, etag in old.items():
                if now.get(name) == etag:
                    continue
                if etag:
                    blob = f"blobs/{_blob(etag)}"
                    if not self.store.copy(blob, self.files.objects, name, blobs[blob]):
                        raise refuse(500, f"version is incomplete: {name}")
                else:
                    self.files.objects.put(name, b"", **FOLDER)
            self.files.objects.delete(n for n in now if n not in old and n not in version["skipped"])   # 当时没记上的不动
        finally:
            self.files.changed_at = time.monotonic()
        return {"restored": version_id, "before": before["id"], "files": version["files"], **self._difference(old, now)}

    def _prune(self):
        """自动记的只留最近 KEEP 个，再清掉没有版本用到的内容。"""
        names = self._names("auto/")
        if len(names) <= KEEP:
            return
        self.store.delete(names[i] for i in sorted(names, reverse=True)[KEEP - KEEP // 10:])   # 一次多清一些，不用每次都来
        used = {_blob(e) for v in self._load_all(self._ids()) for e in v["tree"].values() if e}
        self.store.delete(o["name"] for o in self.store.under("blobs/")[0] if o["name"].removeprefix("blobs/") not in used)


def _blob(etag: str) -> str:
    return etag.strip('"')
