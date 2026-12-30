"""家目录的 HTTP 面（存储服务给编排层的那张脸）。

文件服务有两张脸：
- NFS 导出——给 VM 挂载用的（执行端把家目录当本地盘）；
- 这个 HTTP API——给编排层用的：计算那台 VM 关着，编排层
  照样能读写家目录（读写和执行是两种权限）。

都要 X-Home-Token，path 必须落在导出根目录内。
  GET  /list /read /staged      读
  POST /write                   按到达顺序落盘（见 staging.py）
  /checkpoints* /snapshots/r2*  检查点、离机快照与回滚（见 home_backup.py）
"""
import hmac
import os
import threading
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

import home_backup
import staging
from home_volume import HOME_LOCK, safe_path
from httpjson import JsonHandler

TOKEN = os.environ.get("HOME_API_TOKEN", "")
READ_MAX = 512 * 1024    # 字节；再长只回前面这些
WRITE_MAX = 256 * 1024   # 字节；再长拒收


class Handler(JsonHandler):
    def do_GET(self):
        if not self._allowed():
            return self._deny(403, "bad token")
        if self.path in ("/checkpoints", "/snapshots/r2"):
            return self._backup("GET", {})
        with HOME_LOCK:   # 不读到恢复换到一半的目录
            self._read_routes()

    def do_POST(self):
        if not self._allowed():
            return self._deny(403, "bad token")
        is_backup = self.path.startswith(("/checkpoints", "/snapshots/r2"))
        if self.path != "/write" and not is_backup:
            return self._deny(404, "unknown route")
        try:
            data = self.read_json()
        except Exception:
            return self._deny(400, "bad json")
        if is_backup:
            self._backup("POST", data)
        else:
            self._write(data)

    def do_DELETE(self):
        if not self._allowed():
            return self._deny(403, "bad token")
        self._backup("DELETE", {})

    def _allowed(self):
        """没配口令 = 一律拒绝，不回落成放行。"""
        given = self.headers.get("X-Home-Token", "")
        return bool(TOKEN) and hmac.compare_digest(given.encode(), TOKEN.encode())

    def _deny(self, code, msg):
        self.send_json(code, {"error": msg})

    def _backup(self, method, data):
        handle = (home_backup.handle_snapshots if self.path.startswith("/snapshots/r2")
                  else home_backup.handle_checkpoints)
        self.send_json(*handle(method, self.path, data or {}))

    def _read_routes(self):
        url = urllib.parse.urlparse(self.path)
        rel = urllib.parse.parse_qs(url.query).get("path", [""])[0]
        path = safe_path(rel)
        if path is None:
            self._deny(400, "path outside home")
        elif url.path == "/list":
            if not path.is_dir():
                return self._deny(404, "not a directory")
            self.send_json(200, {"path": rel, "entries": sorted(
                e.name + ("/" if e.is_dir() else "") for e in path.iterdir())})
        elif url.path == "/staged":
            self.send_json(200, {"staged": [
                {"id": r["id"], "path": r["path"], "status": r["status"],
                 "staged_at": r["staged_at"], "applied_at": r.get("applied_at")}
                for _f, r in staging.records()]})
        elif url.path == "/read":
            if not path.is_file():
                return self._deny(404, "not a file")
            self._send_text(path.read_bytes()[:READ_MAX])
        else:
            self._deny(404, "unknown route")

    def _send_text(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _write(self, data):
        rel, content = str(data.get("path", "")), data.get("content", "")
        if not isinstance(content, str) or len(content.encode()) > WRITE_MAX:
            return self._deny(400, "content too large or not text")
        if safe_path(rel) is None or rel == "" or ".git" in Path(rel).parts:
            return self._deny(400, "path not allowed")
        with HOME_LOCK:
            staged_id = staging.enqueue(rel, content, data.get("expected_sha256"))
            try:
                status = staging.apply_pending().get(staged_id, "pending")
            except Exception as e:   # 已经登记好了，后台循环会接着落盘
                print(f"[homeapi] apply on write failed: {e}", flush=True)
                status = "pending"
        self.send_json(202, {"staged_id": staged_id, "status": status})


if __name__ == "__main__":
    threading.Thread(target=staging.apply_loop, daemon=True).start()
    home_backup.start_snapshot_schedule()
    host, _, port = os.environ.get("HOME_API_LISTEN", "0.0.0.0:8499").rpartition(":")
    ThreadingHTTPServer((host, int(port)), Handler).serve_forever()
