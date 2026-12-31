"""HatchOS VM 自己的文件：工作文件夹、脚本技能，和它们的留底。沙箱睡着、整台计算 VM 关着，都照样读写。

沙箱醒来时经 NFS 挂上 workspace 和 skills，睡下就放掉；页面和助手经这里看到的是同一份。
沙箱里的命令想放什么就放什么（包括指到外面的软链接），所以本进程先把自己关进这棵树（chroot）再接活：
无论里面怎么摆，都够不着家目录和这台机器上的任何别的东西。家目录也从不挂进沙箱。

增删改查和历史版本见 filesapi.py；另有 /checkpoints*（见 checkpoints.py）。恢复前要先让沙箱睡下，由调用方保证。
"""
import codecs
import gzip  # noqa: F401  tarfile 用到时才装，关进去之后就找不到了
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

import checkpoints
from files import Files
from filesapi import FilesHandler
from versions import Versions

TOPS = ("workspace", "skills")


def lock_in(root):
    """关进去之后，进程看到的 / 就是这棵树；磁盘上的模块再也装不了，所以要用的都在前面装好。"""
    codecs.lookup("iso-8859-1")
    os.chroot(root)
    os.chdir("/")


def make_handler(root: str, mounted):
    base = Path(root)
    for top in TOPS:
        (base / top).mkdir(exist_ok=True)
    store = checkpoints.Store(str(base / "checkpoints"), "sbx", "sandbox", {t: str(base / t) for t in TOPS})

    class Handler(FilesHandler):
        files = Files(root, mounted, TOPS)
        versions = Versions(files, base / "versions")

        def get(self, path, query):
            if path.startswith("/checkpoints") and path.endswith("/archive"):
                return self._archive(path.split("/")[2])
            return self._checkpoint("GET", path, {}) or super().get(path, query)

        def post(self, path, data):
            return self._checkpoint("POST", path, data) or super().post(path, data)

        def remove(self, path, _query):
            return self._checkpoint("DELETE", path, {}) or super().remove(path, _query)

        def _checkpoint(self, method, path, data):
            if not path.startswith("/checkpoints"):
                return None
            with self.files.lock:
                self.files.require_mounted()
                return checkpoints.handle(store, method, path, data)

        def _archive(self, cid):
            """整包给出去：复制沙箱时按留底灌新机器用。"""
            try:
                data = Path(store.paths(cid)[0]).read_bytes()
            except (checkpoints.NotFound, FileNotFoundError):
                return 404, {"error": f"no such checkpoint: {cid}"}
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return None
    return Handler


if __name__ == "__main__":
    where = sys.argv[1]
    assert os.path.ismount(where) or os.path.ismount(f"{where}/workspace"), f"{where} 没有挂上"
    host, _, port = os.environ.get("SANDBOX_API_LISTEN", "0.0.0.0:8498").rpartition(":")
    server = ThreadingHTTPServer((host, int(port)), None)
    lock_in(where)
    server.RequestHandlerClass = make_handler("/", lambda: True)
    print("[sandboxapi] up", flush=True)
    server.serve_forever()
