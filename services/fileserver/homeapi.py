"""家目录的只读 API 面（存储服务给编排层的那张脸）。

文件服务有两张脸：
- NFS 导出——给 VM 挂载用的（执行端把家目录当本地盘）；
- 这个只读 HTTP API——给 VM 外面的编排层用的：VM 不启动时，编排层
  照样能读家目录里的 memory 和 skill 定义（读和执行是两种权限）。

只读、无写路径；path 必须落在导出根目录内；要 X-Home-Token。
"""
import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path("/export/home")
TOKEN = os.environ.get("HOME_API_TOKEN", "")
MAX_BYTES = 512 * 1024


def safe_path(rel: str) -> Path | None:
    p = (ROOT / rel).resolve()
    return p if p == ROOT or ROOT in p.parents else None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _deny(self, code, msg):
        body = json.dumps({"error": msg}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if TOKEN and self.headers.get("X-Home-Token") != TOKEN:
            return self._deny(403, "bad token")
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        rel = q.get("path", [""])[0]
        p = safe_path(rel)
        if p is None:
            return self._deny(400, "path outside home")
        if u.path == "/list":
            if not p.is_dir():
                return self._deny(404, "not a directory")
            names = sorted(e.name + ("/" if e.is_dir() else "") for e in p.iterdir())
            body = json.dumps({"path": rel, "entries": names}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/read":
            if not p.is_file():
                return self._deny(404, "not a file")
            data = p.read_bytes()[:MAX_BYTES]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self._deny(404, "unknown route")


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8499), H).serve_forever()
