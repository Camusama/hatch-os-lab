"""环境检查点：把一组目录打成 tar.gz + json 元数据，可列、可恢复、可删。

sandbox 与 fileserver 各带一份相同的本文件（各自独立构建镜像，和
transport.py 同一做法），改动时两边一起改。

这是 Sprites checkpoint 在容器形态下的等价物，不是块级快照：每次都是
全量文件拷贝，只含目录内容，不含内存、进程和目录之外的文件系统。
调用方负责在 restore 前停掉目标环境的活动；本模块的锁只保证
建 / 恢复 / 删三者互斥。
"""
import copy
import json
import os
import re
import shutil
import tarfile
import threading
import time

ID_OK = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
# 归档都是本模块从真实目录树打出来的，要原样还原权限位，不要过滤器改写
_EXTRACT = {"filter": "fully_trusted"} if hasattr(tarfile, "fully_trusted_filter") else {}


class NotFound(Exception):
    pass


class Store:
    def __init__(self, directory, prefix, target, roots, skip=()):
        """roots: {归档内顶层名: 目录}；skip: 归档内路径，不打包、恢复时也不动。"""
        self.dir = directory
        self.prefix = prefix
        self.target = target
        self.roots = roots
        self.skip = set(skip)
        self.lock = threading.Lock()
        os.makedirs(directory, exist_ok=True)

    def paths(self, cid):
        if not ID_OK.match(cid):
            raise NotFound(cid)
        base = os.path.join(self.dir, f"{self.prefix}-{cid}")
        return base + ".tar.gz", base + ".json"

    def create(self, name=""):
        cid = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + os.urandom(3).hex()
        tar_path, meta_path = self.paths(cid)
        files = 0

        def keep(info):
            nonlocal files
            if info.name in self.skip:
                return None
            if not info.isdir():
                files += 1
            return info

        with self.lock:
            tmp = tar_path + ".tmp"
            try:
                with tarfile.open(tmp, "w:gz", compresslevel=6) as tar:
                    for arc, path in self.roots.items():
                        tar.add(path, arcname=arc, filter=keep)
                os.replace(tmp, tar_path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            meta = {"id": cid, "target": self.target, "name": str(name or "")[:100],
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "size_bytes": os.path.getsize(tar_path), "files": files}
            # 元数据最后落盘：列得出来的检查点，归档一定是完整的
            with open(meta_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
            os.replace(meta_path + ".tmp", meta_path)
        return meta

    def list(self):
        out = []
        for fn in sorted(os.listdir(self.dir), reverse=True):
            if not (fn.startswith(self.prefix + "-") and fn.endswith(".json")):
                continue
            try:
                with open(os.path.join(self.dir, fn), encoding="utf-8") as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                pass   # 刚被删掉，或元数据坏了：不列它，别的照列
        return out

    def verify(self, cid):
        """把归档从头读到尾（含 gzip CRC）。恢复要先清空目录，
        坏归档必须在清空之前就被发现。"""
        tar_path, meta_path = self.paths(cid)
        if not (os.path.isfile(tar_path) and os.path.isfile(meta_path)):
            raise NotFound(cid)
        with tarfile.open(tar_path, "r|gz") as tar:
            for _ in tar:
                pass

    def restore(self, cid):
        with self.lock:
            self.verify(cid)
            for arc, path in self.roots.items():
                self._clear(arc, path)
            files = 0
            with tarfile.open(self.paths(cid)[0], "r:gz") as tar:
                members = tar.getmembers()
                for arc, path in self.roots.items():
                    inside = self._relative_members(members, arc)
                    files += sum(not m.isdir() for m in inside)
                    tar.extractall(path, members=inside, **_EXTRACT)
            return {"restored": cid, "files": files}

    @staticmethod
    def _relative_members(members, arc):
        """归档里属于 arc 这一支的条目，名字改成相对 arc 的路径，好直接解到目标目录。
        改的是副本：就地改的话，workspace/skills/x 改名成 skills/x，会被当成 skills 那一支再解一遍。"""
        inside = [copy.copy(m) for m in members if m.name == arc or m.name.startswith(arc + "/")]
        for m in inside:
            m.name = m.name[len(arc):].lstrip("/") or "."
            if m.islnk():  # 硬链接目标也是归档内路径
                m.linkname = m.linkname[len(arc):].lstrip("/")
        return inside

    def _clear(self, arc, path):
        """清空目录内容但保留目录本身（它是挂载点）。"""
        def unlock(func, p, _exc):
            # 没有 DAC_OVERRIDE 时，只读目录里的东西要先放开目录权限才删得掉
            os.chmod(os.path.dirname(p), 0o700)
            if os.path.isdir(p) and not os.path.islink(p):
                os.chmod(p, 0o700)
                shutil.rmtree(p)
            else:
                os.unlink(p)

        for name in os.listdir(path):
            if f"{arc}/{name}" in self.skip:
                continue
            p = os.path.join(path, name)
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, onerror=unlock)
            else:
                os.unlink(p)

    def delete(self, cid):
        tar_path, meta_path = self.paths(cid)
        with self.lock:
            if not os.path.isfile(meta_path):
                raise NotFound(cid)
            os.unlink(meta_path)
            if os.path.exists(tar_path):
                os.unlink(tar_path)
        return {"deleted": cid}


def handle(store, method, path, body, restore=None):
    """/checkpoints* 的公共路由，返回 (状态码, 对象)。restore 可换成
    调用方带停机步骤的版本。"""
    parts = path.strip("/").split("/")
    try:
        if parts == ["checkpoints"] and method == "GET":
            return 200, {"checkpoints": store.list()}
        if parts == ["checkpoints"] and method == "POST":
            return 200, store.create(body.get("name", ""))
        if len(parts) == 3 and parts[2] == "restore" and method == "POST":
            return 200, (restore or store.restore)(parts[1])
        if len(parts) == 2 and method == "DELETE":
            return 200, store.delete(parts[1])
    except NotFound as e:
        return 404, {"error": f"no such checkpoint: {e}"}
    except Exception as e:
        return 500, {"error": f"checkpoint operation failed: {type(e).__name__}: {e}"}
    return 404, {"error": "not found"}
