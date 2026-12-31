"""文件树的 HTTP 接口，三处文件（r2api.py）共用。都要 X-Home-Token。

  GET  /list /file ?path=       看目录；看一个文件（JSON：内容、哈希、是不是文本、截断没有）
  GET  /raw ?path=              整个文件原样给，用来下载
  POST /write                   {path, content, expected_sha256?, must_be_new?}
  POST /mkdir /move /delete     {path}、{path, to}、{path, expected_sha256?, recursive?}
  GET  /versions /versions/<id> 历史版本；退回那一版会改动什么
  POST /versions /versions/<id>/restore   记一版 {label}；整棵退回
"""
import hmac
import os
import shutil
import urllib.parse

from httpjson import JsonHandler
from rules import Refused, refuse

TOKEN = os.environ.get("HOME_API_TOKEN", "")


class FilesHandler(JsonHandler):
    files = versions = None   # 由各服务填：objectfiles / objectversions，或 own_disk 里的 Files / Versions

    def do_GET(self):
        self._answer(self.get, None)

    def do_POST(self):
        self._answer(self.post, self.read_json)

    def do_DELETE(self):
        self._answer(self.remove, None)

    def _answer(self, route, read_body):
        """验口令、收内容、把拒绝和出错都翻成 JSON。route 返回 (状态码, 对象)，自己已经答过的返回 None。"""
        if not self._allowed():
            return self.send_json(403, {"error": "bad token"})
        url = urllib.parse.urlparse(self.path)
        try:
            if read_body:
                try:
                    data = read_body()
                    assert isinstance(data, dict)
                except Exception:
                    raise refuse(400, "bad json") from None
            else:
                data = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
            answer = route(url.path, data)
        except Refused as e:
            answer = e.code, e.obj
        except Exception as e:
            print(f"[files] {self.command} {url.path} failed: {type(e).__name__}: {e}", flush=True)
            answer = 500, {"error": f"{type(e).__name__}: {e}"}
        if answer:
            self.send_json(*answer)

    def _allowed(self):
        """没配口令 = 一律拒绝，不回落成放行。"""
        given = self.headers.get("X-Home-Token", "")
        return bool(TOKEN) and hmac.compare_digest(given.encode(), TOKEN.encode())

    def get(self, path, query):
        if path == "/raw":
            return self._send_raw(query.get("path", ""))
        with self.files.reading():   # 本地盘上的那份要拿锁，免得读到恢复换到一半的目录
            if path == "/list":
                return 200, self.files.list_dir(query.get("path", ""))
            if path == "/file":
                return 200, self.files.read(query.get("path", ""))
            if path == "/versions":
                return 200, {"versions": self.versions.all()}
            if path.startswith("/versions/"):
                return 200, self.versions.compare(path.split("/")[2])
        raise refuse(404, "unknown route")

    def post(self, path, data):
        rel = str(data.get("path", ""))
        with self.files.lock:
            if path == "/write":
                self.files.check_writable(rel, data.get("content", ""))
                return 200, self.files.write(rel, data.get("content", ""), data.get("expected_sha256"),
                                             data.get("must_be_new") is True)
            if path == "/mkdir":
                return 200, self.files.make_dir(rel)
            if path == "/move":
                return 200, self.files.move(rel, str(data.get("to", "")))
            if path == "/delete":
                return 200, self.files.delete(rel, data.get("expected_sha256"), data.get("recursive") is True)
            if path == "/versions":
                return 200, self.versions.capture(data.get("label", ""))
            if path.startswith("/versions/") and path.endswith("/restore"):
                return 200, self.restore_version(path.split("/")[2])
        raise refuse(404, "unknown route")

    def remove(self, path, _query):
        raise refuse(404, "unknown route")

    def restore_version(self, version_id):
        return self.versions.restore(version_id)

    def _send_raw(self, rel):
        with self.files.lock:
            f = open(self.files.file(rel), "rb")
        with f:   # 打开之后不用拿着锁：大文件传很久，也不挡别人
            size = os.fstat(f.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            shutil.copyfileobj(f, _Upto(self.wfile, size))


class _Upto:
    """传的途中文件变长了，也只送说好的那么多。"""

    def __init__(self, out, left):
        self.out, self.left = out, left

    def write(self, data):
        self.out.write(data[:self.left])
        self.left -= min(len(data), self.left)
