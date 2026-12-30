"""家目录的 HTTP 面（存储服务给编排层的那张脸）。

文件服务有两张脸：
- NFS 导出——给 VM 挂载用的（执行端把家目录当本地盘）；
- 这个 HTTP API——给编排层用的：计算那台 VM 关着，编排层
  照样能读写家目录（读写和执行是两种权限）。

增删改查和历史版本见 filesapi.py，家目录另有：
  GET  /read /staged            原文（最多 512 KB）；排队写入的状态
  POST /write                   按到达顺序落盘，盘没挂上就先排着（见 staging.py）
  /checkpoints* /snapshots/r2*  检查点、离机快照与回滚（见 home_backup.py）
"""
import os
import threading
from http.server import ThreadingHTTPServer

import home_backup
import staging
import volume_watch
from files import READ_MAX
from filesapi import FilesHandler
from home_volume import HOME, HOME_LOCK
from versions import Versions

BACKUPS = {"/checkpoints": home_backup.handle_checkpoints, "/snapshots/r2": home_backup.handle_snapshots}


class Handler(FilesHandler):
    files = HOME
    versions = Versions(HOME, "/export/.versions/home")

    def get(self, path, query):
        if path in BACKUPS:
            return BACKUPS[path]("GET", path, {})
        if path == "/read":
            with HOME_LOCK, open(self.files.file(query.get("path", "")), "rb") as f:
                return self._send_text(f.read(READ_MAX))
        if path == "/staged":
            with HOME_LOCK:
                return 200, {"staged": [
                    {"id": r["id"], "path": r["path"], "status": r["status"],
                     "staged_at": r["staged_at"], "applied_at": r.get("applied_at")}
                    for _f, r in staging.records()]}
        return super().get(path, query)

    def post(self, path, data):
        backup = next((handle for prefix, handle in BACKUPS.items() if path.startswith(prefix)), None)
        if backup:
            return backup("POST", path, data)
        if path == "/write":
            return self._write(data)
        with HOME_LOCK:   # 先来的写入先落盘，后面的改动才接在它后面
            staging.apply_pending()
        return super().post(path, data)

    def remove(self, path, _query):
        return home_backup.handle_checkpoints("DELETE", path, {})

    def restore_version(self, version_id):
        with home_backup.nfs_paused():
            return super().restore_version(version_id)

    def _send_text(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _write(self, data):
        rel, content = str(data.get("path", "")), data.get("content", "")
        with HOME_LOCK:
            self.files.check_writable(rel, content)
            staged_id = staging.enqueue(rel, content, data.get("expected_sha256"), data.get("must_be_new") is True)
            try:
                status = staging.apply_pending().get(staged_id, "pending")
            except Exception as e:   # 已经登记好了，后台循环会接着落盘
                print(f"[homeapi] apply on write failed: {e}", flush=True)
                status = "pending"
        return 202, {"staged_id": staged_id, "status": status}


if __name__ == "__main__":
    threading.Thread(target=staging.apply_loop, daemon=True).start()
    threading.Thread(target=volume_watch.watch, daemon=True).start()
    home_backup.start_snapshot_schedule()
    host, _, port = os.environ.get("HOME_API_LISTEN", "0.0.0.0:8499").rpartition(":")
    ThreadingHTTPServer((host, int(port)), Handler).serve_forever()
