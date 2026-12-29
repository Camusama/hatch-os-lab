"""家目录的只读 API 面（存储服务给编排层的那张脸）。

文件服务有两张脸：
- NFS 导出——给 VM 挂载用的（执行端把家目录当本地盘）；
- 这个只读 HTTP API——给 VM 外面的编排层用的：VM 不启动时，编排层
  照样能读家目录里的 memory 和 skill 定义（读和执行是两种权限）。

读写都要 X-Home-Token，path 必须落在导出根目录内。写不直写，先暂存。
/checkpoints*：家目录的检查点与回滚（tar 快照，见 checkpoints.py）。
/snapshots/r2*：同一种 tar 的离机副本，放 R2，定时自动打（见 r2snap.py）。
"""
import calendar
import hashlib
import hmac
import json
import os
import signal
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import checkpoints
import r2snap

ROOT = Path("/export/home")
STAGED = Path("/export/.staged")
STAGED.mkdir(parents=True, exist_ok=True)
TOKEN = os.environ.get("HOME_API_TOKEN", "")
MAX_BYTES = 512 * 1024
WRITE_MAX = 256 * 1024
# 检查点放在导出根之外的独立卷上，VM 的 NFS 挂载里看不见。
# .vm-alive 是 VM 的实时心跳，不属于环境内容：打进去再恢复，
# 旧时间戳会让 applier 误判 VM 离线。
# lost+found 是 ext4 自己的目录，同样不属于家目录内容。
def _store(directory):
    return checkpoints.Store(directory, "home", "home", {"home": str(ROOT)},
                             skip=("home/.vm-alive", "home/lost+found"))


CHECKPOINTS = _store("/export/.checkpoints")
# 家目录与暂存队列的唯一一把锁：applier 落盘、收写、读、打包、恢复都拿着它做。
# 恢复期间到达的 /write 因此排在恢复之后入队，按新内容落盘。
HOME_LOCK = threading.Lock()
DRAIN_TIMEOUT = 30   # 秒；建检查点前等暂存队列排空的上限
# R2 快照操作互斥。加锁顺序固定为先 SNAP_LOCK 后 HOME_LOCK；
# 网络传输只占 SNAP_LOCK，家目录的读写不用等上传下载。
SNAP_LOCK = threading.Lock()
SNAP_RETRY = 600     # 秒；定时快照失败后的重试间隔


def safe_path(rel: str) -> Path | None:
    p = (ROOT / rel).resolve()
    return p if p == ROOT or ROOT in p.parents else None


# ---------- 写暂存（lent-copies 语义的云形态） ----------
# VM 关着时编排层要写家目录：不直写、不假装成功，先暂存到导出区
# 之外的暂存区；VM 在线（心跳新鲜）后由 applier 按序落盘。落盘前
# 若给了 expected_sha256 且与现文件不符 → 标 conflict，绝不覆盖。

def _staged_records():
    out = []
    for f in sorted(STAGED.glob("*.json")):
        try:
            out.append((f, json.loads(f.read_text())))
        except Exception:
            pass
    return out


def _save_record(f: Path, rec: dict):
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False))
    tmp.replace(f)


def _vm_alive() -> bool:
    try:
        return time.time() - (ROOT / ".vm-alive").stat().st_mtime < 45
    except Exception:
        return False


def _apply_pending():
    if not _vm_alive():
        return
    for f, rec in _staged_records():
        if rec.get("status") != "pending":
            continue
        target = safe_path(rec["path"])
        if target is None:
            rec["status"] = "rejected-path"
            _save_record(f, rec)
            continue
        exp = rec.get("expected_sha256")
        if exp is not None:
            cur = (hashlib.sha256(target.read_bytes()).hexdigest()
                   if target.is_file() else None)
            if cur != exp:
                rec["status"] = "conflict"
                _save_record(f, rec)
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".staged-tmp")
        tmp.write_text(rec["content"])
        tmp.replace(target)
        rec["status"] = "applied"
        rec["applied_at"] = time.time()
        _save_record(f, rec)


def _applier_loop():
    while True:
        try:
            with HOME_LOCK:
                _apply_pending()
        except Exception as e:
            print(f"[homeapi] applier error: {e}", flush=True)
        time.sleep(3)


def _pending():
    return [(f, r) for f, r in _staged_records() if r.get("status") == "pending"]


class Refused(Exception):
    def __init__(self, code, obj):
        super().__init__(obj["error"])
        self.code, self.obj = code, obj


def _require_mounted():
    """/export/home 卸载后（优雅停机途中）只剩一个空目录：
    打包会得到一份空快照，恢复会写进容器层。"""
    if not os.path.ismount(ROOT):
        raise Refused(503, {"error": "home volume is not mounted"})


def create_drained(store, name):
    """先排空暂存队列再打包：已回 202 的写不能漏在快照外面。
    确认无 pending 与打包在同一次持锁内完成，中间插不进新写；
    等待时放开锁（VM 离线时排不空），读写照常。"""
    deadline = time.monotonic() + DRAIN_TIMEOUT
    while True:
        with HOME_LOCK:
            _require_mounted()
            reason = "VM offline"
            try:
                _apply_pending()
            except Exception as e:
                reason = f"apply failed: {type(e).__name__}: {e}"
            left = len(_pending())
            if not left:
                return store.create(name)
        if time.monotonic() >= deadline:
            raise Refused(409, {
                "error": f"{left} staged write(s) still pending after "
                         f"{DRAIN_TIMEOUT}s ({reason}); checkpoint not created",
                "pending": left})
        time.sleep(0.5)


def _signal_nfs(sig):
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                if (p / "comm").read_text().strip() == "ganesha.nfsd":
                    os.kill(int(p.name), sig)
            except (FileNotFoundError, ProcessLookupError):
                pass


def restore_checkpoint(cid, store=CHECKPOINTS):
    """调用方持有 HOME_LOCK，applier 在整个恢复期间停着。
    恢复前排队的写属于被回滚掉的时间段，先标 superseded，永不落盘；
    在这之前先验归档，编号不存在或归档损坏时不能白白作废排队的写。
    换内容期间冻结 NFS 服务进程：VM 是 hard 挂载，读写会原地等待，
    换完再放行，不会有写入落进换到一半的目录里。"""
    _require_mounted()
    store.verify(cid)
    for f, rec in _pending():
        rec["status"] = "superseded"
        rec["superseded_by"] = cid
        _save_record(f, rec)
    _signal_nfs(signal.SIGSTOP)
    try:
        return store.restore(cid)
    finally:
        _signal_nfs(signal.SIGCONT)


# ---------- R2 快照 ----------

def create_r2_snapshot(name, source):
    with SNAP_LOCK, tempfile.TemporaryDirectory(prefix="r2snap-") as tmp:
        store = _store(tmp)
        meta = create_drained(store, name)
        r2 = r2snap.R2()
        out = r2.upload(store, meta, source)
        try:
            gone = r2.prune()
        except Exception as e:   # 快照已经在桶里了，清理下次再做
            print(f"[r2snap] prune failed: {type(e).__name__}: {e}", flush=True)
        else:
            if gone:
                print(f"[r2snap] pruned {gone}", flush=True)
    print(f"[r2snap] uploaded {json.dumps(out, ensure_ascii=False)}", flush=True)
    return out


def restore_r2_snapshot(sid):
    with SNAP_LOCK, tempfile.TemporaryDirectory(prefix="r2snap-") as tmp:
        store = _store(tmp)
        r2snap.R2().download(store, sid)
        with HOME_LOCK:
            return restore_checkpoint(sid, store)


def handle_snapshots(method, path, body):
    parts = path.strip("/").split("/")   # snapshots / r2 / <id> / restore
    try:
        if not r2snap.configured():
            return 503, {"error": "R2_* not configured"}
        if len(parts) == 2 and method == "GET":
            return 200, {"snapshots": r2snap.R2().list()}
        if len(parts) == 2 and method == "POST":
            return 200, create_r2_snapshot(body.get("name", ""), "manual")
        if len(parts) == 4 and parts[3] == "restore" and method == "POST":
            return 200, restore_r2_snapshot(parts[2])
    except checkpoints.NotFound as e:
        return 404, {"error": f"no such snapshot: {e}"}
    except Refused as e:
        return e.code, e.obj
    except Exception as e:
        return 500, {"error": f"snapshot operation failed: {type(e).__name__}: {e}"}
    return 404, {"error": "not found"}


def _snapshot_loop(period):
    """到期时间按 R2 里最近一份定时快照算，不按进程启动算：
    频繁重启不会把快照无限推迟。一份都没有就立刻打。"""
    while True:
        try:
            last = max((calendar.timegm(time.strptime(m["created_at"], "%Y-%m-%dT%H:%M:%SZ"))
                        for m in r2snap.R2().list() if m.get("source") == "scheduled"),
                       default=0)
            wait = last + period - time.time()
            if wait <= 0:
                create_r2_snapshot("scheduled", "scheduled")
                wait = period
        except Exception as e:
            print(f"[r2snap] scheduled snapshot failed: {type(e).__name__}: {e}", flush=True)
            wait = min(SNAP_RETRY, period)
        time.sleep(wait)


def start_snapshot_thread():
    hours = float(os.environ.get("HOME_R2_SNAPSHOT_HOURS") or 24)
    if hours <= 0 or not r2snap.configured():
        print(f"[r2snap] scheduler disabled (hours={hours:g}, "
              f"configured={r2snap.configured()})", flush=True)
        return
    threading.Thread(target=_snapshot_loop, args=(hours * 3600,), daemon=True).start()
    print(f"[r2snap] scheduler started, every {hours:g}h, keep {r2snap.KEEP}", flush=True)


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

    def _checkpoints(self, method, data=None):
        if self.path.startswith("/snapshots/r2"):
            code, obj = handle_snapshots(method, self.path, data or {})
        elif method == "POST" and self.path.strip("/") == "checkpoints":
            try:
                code, obj = 200, create_drained(CHECKPOINTS, (data or {}).get("name", ""))
            except Refused as e:
                code, obj = e.code, e.obj
            except Exception as e:
                code, obj = 500, {"error": f"checkpoint operation failed: {type(e).__name__}: {e}"}
        else:
            with HOME_LOCK:
                code, obj = checkpoints.handle(CHECKPOINTS, method, self.path,
                                               data or {}, restore=restore_checkpoint)
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        """没配口令 = 一律拒绝，不回落成放行。"""
        given = self.headers.get("X-Home-Token", "")
        return bool(TOKEN) and hmac.compare_digest(given.encode(), TOKEN.encode())

    def do_DELETE(self):
        if not self._allowed():
            return self._deny(403, "bad token")
        self._checkpoints("DELETE")

    def do_GET(self):
        if not self._allowed():
            return self._deny(403, "bad token")
        if self.path in ("/checkpoints", "/snapshots/r2"):
            return self._checkpoints("GET")
        with HOME_LOCK:   # 不读到恢复换到一半的目录
            self._read_routes()

    def _read_routes(self):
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
        elif u.path == "/staged":
            items = [{"id": r["id"], "path": r["path"],
                      "status": r["status"], "staged_at": r["staged_at"],
                      "applied_at": r.get("applied_at")}
                     for _f, r in _staged_records()]
            body = json.dumps({"staged": items}).encode()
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


    def do_POST(self):
        if not self._allowed():
            return self._deny(403, "bad token")
        is_checkpoint = self.path.startswith(("/checkpoints", "/snapshots/r2"))
        if self.path != "/write" and not is_checkpoint:
            return self._deny(404, "unknown route")
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._deny(400, "bad json")
        if is_checkpoint:
            return self._checkpoints("POST", data)
        rel = str(data.get("path", ""))
        content = data.get("content", "")
        if not isinstance(content, str) or len(content.encode()) > WRITE_MAX:
            return self._deny(400, "content too large or not text")
        if safe_path(rel) is None or rel == "" or ".git" in Path(rel).parts:
            return self._deny(400, "path not allowed")
        with HOME_LOCK:   # 编号在锁内取：文件名顺序就是入队顺序
            rid = f"{int(time.time() * 1000)}-{os.urandom(3).hex()}"
            rec = {"id": rid, "path": rel, "content": content,
                   "expected_sha256": data.get("expected_sha256"),
                   "staged_at": time.time(), "status": "pending"}
            _save_record(STAGED / f"{rid}.json", rec)
        body = json.dumps({"staged_id": rid, "status": "pending",
                           "note": "VM 在线后自动落盘；落盘前读不到是正常的"}).encode()
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    threading.Thread(target=_applier_loop, daemon=True).start()
    start_snapshot_thread()
    ThreadingHTTPServer(("0.0.0.0", 8499), H).serve_forever()
