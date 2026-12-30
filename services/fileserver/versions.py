"""一棵文件树的历史版本：每个版本记下「哪个路径是哪份内容」，内容按哈希只存一份。

没变过的文件不重读也不重存，所以每一轮对话动文件之前都可以记一次。和 checkpoints.py 的整包存档互不相干：
那个是用户要的、一直留着；这个是自动记的，只留最近的一批。
缓存类的文件夹和特别大的文件不记，恢复时也不动它们，版本里写明有哪些。
调用方拿着这棵树的锁。
"""
import json
import os
import re
import shutil
import stat
import time
from pathlib import Path

from files import HIDDEN, Files, refuse, sha256_of

KEEP = 300                       # 最多留多少个版本
FILE_MAX = 16 * 1024 * 1024      # 再大的单个文件不记
TREE_MAX = 20000                 # 条目再多就不记了，免得每一轮都卡在这里
CACHES = {".hfcache", ".cache", "node_modules", "__pycache__", ".venv", "venv", ".outputs"}
ID_OK = re.compile(r"\d{13}-[0-9a-f]{6}")


class Versions:
    def __init__(self, files: Files, directory):
        self.files, self.dir = files, Path(directory)
        self.blobs = self.dir / "blobs"

    # ---- 记 ----
    def capture(self, label: str = "") -> dict:
        """记下现在的样子。和最近一个版本一模一样就直接用它，不另记。"""
        self.files.require_mounted()
        self.blobs.mkdir(parents=True, exist_ok=True)
        newest = next(iter(self._ids()), None)
        last = self._load(newest) if newest else {"tree": {}}
        tree, skipped = self._scan(last["tree"])
        if newest and self._same(tree, last["tree"]):
            return {**self._public(last), "unchanged": True}
        number = max(int(time.time() * 1000), int(newest.split("-")[0]) + 1 if newest else 0)
        version = {"id": f"{number}-{os.urandom(3).hex()}", "created_at": time.time(), "label": str(label)[:200],
                   "files": sum("sha" in e for e in tree.values()), "skipped": skipped, "tree": tree}
        tmp = self.dir / "new.tmp"
        tmp.write_text(json.dumps(version, ensure_ascii=False))
        tmp.replace(self.dir / f"{version['id']}.json")
        self._prune()
        return {**self._public(version), "unchanged": False}

    def _scan(self, known: dict) -> tuple[dict, list[str]]:
        tree, skipped = {}, []
        starts = [self.files.root / t for t in self.files.tops] or [self.files.root]
        for start in starts:
            for folder, dirs, names in os.walk(start):   # 不跟软链接走
                here = Path(folder)
                for name in [d for d in dirs if d in CACHES]:
                    skipped.append(str((here / name).relative_to(self.files.root)))
                dirs[:] = [d for d in dirs if d not in CACHES and not (here == self.files.root and d in HIDDEN)]
                for name in [*dirs, *names]:
                    if here == self.files.root and name in HIDDEN or name.endswith(".staged-tmp"):
                        continue
                    self._record(here / name, known, tree, skipped)
                    if len(tree) > TREE_MAX:
                        raise refuse(413, f"more than {TREE_MAX} files, version not recorded")
        return tree, skipped

    def _record(self, path: Path, known: dict, tree: dict, skipped: list[str]):
        rel = str(path.relative_to(self.files.root))
        try:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                tree[rel] = {"link": os.readlink(path)}
            elif stat.S_ISDIR(info.st_mode):
                tree[rel] = {"dir": info.st_mode & 0o777}
            elif not stat.S_ISREG(info.st_mode) or info.st_size > FILE_MAX:
                skipped.append(rel)
            else:
                seen = [info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
                before = known.get(rel, {})
                sha = before["sha"] if before.get("seen") == seen else self._keep(path)
                tree[rel] = {"sha": sha, "mode": info.st_mode & 0o777, "seen": seen}
        except FileNotFoundError:
            pass   # 列出来之后被正在跑的命令删了

    def _keep(self, path: Path) -> str:
        """存一份内容。先抄再算哈希：抄的途中被改了，记下的仍是抄到的那份。"""
        tmp = self.blobs / "new.tmp"
        shutil.copyfile(path, tmp)
        sha = sha256_of(tmp)
        tmp.replace(self.blobs / sha)
        return sha

    @staticmethod
    def _same(a: dict, b: dict) -> bool:
        def bare(tree):
            return {k: {x: y for x, y in e.items() if x != "seen"} for k, e in tree.items()}
        return bare(a) == bare(b)

    # ---- 看 ----
    def all(self) -> list[dict]:
        return [self._public(self._load(i)) for i in self._ids()]

    def _ids(self) -> list[str]:
        """新的在前。"""
        return sorted((f.stem for f in self.dir.glob("*.json") if ID_OK.fullmatch(f.stem)), reverse=True)

    def _load(self, version_id: str) -> dict:
        path = self.dir / f"{version_id}.json"
        if not ID_OK.fullmatch(version_id) or not path.is_file():
            raise refuse(404, f"no such version: {version_id}")
        return json.loads(path.read_text())

    @staticmethod
    def _public(version: dict) -> dict:
        return {k: version[k] for k in ("id", "created_at", "label", "files", "skipped") if k in version}

    def compare(self, version_id: str) -> dict:
        """从现在退回那个版本，哪些会改回去、哪些会找回来、哪些会没有。只列文件，不列文件夹。"""
        old = self._load(version_id)["tree"]
        now, _ = self._scan(self._load(self._ids()[0])["tree"])
        return self._difference(old, now)

    @staticmethod
    def _difference(old: dict, now: dict) -> dict:
        def body(e):
            return e.get("sha") or e.get("link")
        files = lambda tree: {k: body(e) for k, e in tree.items() if "dir" not in e}   # noqa: E731
        a, b = files(old), files(now)
        return {"changed": sorted(k for k in a if k in b and a[k] != b[k]),
                "back": sorted(k for k in a if k not in b), "gone": sorted(k for k in b if k not in a)}

    # ---- 退回 ----
    def restore(self, version_id: str) -> dict:
        """整棵树退回那个版本；退之前先把现在的记下来，所以退错了还能再退回去。没记进版本的文件不动。"""
        self._load(version_id)   # 编号不对就别白记一次
        before = self.capture("退回之前")
        old = self._load(version_id)["tree"]   # 刚才那次可能正好把它清掉了
        lost = [k for k, e in old.items() if "sha" in e and not (self.blobs / e["sha"]).is_file()]
        if lost:
            raise refuse(500, f"version is incomplete: {lost[0]}")
        now, _ = self._scan(self._load(before["id"])["tree"])
        change = self._difference(old, now)
        for rel in sorted((k for k in now if self._kind(now[k]) != self._kind(old.get(k))), reverse=True):
            self._remove(self.files.root / rel, "dir" in now[rel])   # 从里往外
        for rel in sorted(old):   # 从外往里
            if self._plain(old[rel]) != self._plain(now.get(rel)):
                self._put(self.files.root / rel, old[rel])
        return {"restored": version_id, "before": before["id"], **change}

    @staticmethod
    def _kind(entry):
        return None if entry is None else "dir" if "dir" in entry else "link" if "link" in entry else "file"

    @staticmethod
    def _plain(entry):
        return entry and {k: v for k, v in entry.items() if k != "seen"}

    @staticmethod
    def _remove(path: Path, is_dir: bool):
        try:
            path.rmdir() if is_dir else path.unlink()
        except (FileNotFoundError, OSError) as exc:
            if not is_dir:
                raise
            print(f"[versions] kept {path.name}: {exc}", flush=True)   # 里面还有没记进版本的文件

    def _put(self, path: Path, entry: dict):
        if "dir" in entry:
            path.mkdir(parents=True, exist_ok=True)
            path.chmod(entry["dir"])
        elif "link" in entry:
            path.unlink(missing_ok=True)
            path.symlink_to(entry["link"])
        else:
            tmp = path.with_name(f".{os.urandom(4).hex()}.staged-tmp")
            shutil.copyfile(self.blobs / entry["sha"], tmp)
            tmp.chmod(entry["mode"])
            tmp.replace(path)

    def _prune(self):
        """只留最近 KEEP 个版本，再清掉没有版本用到的内容。"""
        ids = self._ids()
        if len(ids) <= KEEP:
            return
        for old in ids[KEEP - KEEP // 10:]:   # 一次多清一些，不用每次都来
            (self.dir / f"{old}.json").unlink()
        used = {e["sha"] for i in self._ids() for e in self._load(i)["tree"].values() if "sha" in e}
        for blob in self.blobs.iterdir():
            if blob.name not in used:
                blob.unlink()
