"""家目录的备份与恢复：本机检查点，和放在 R2 的离机快照（定时自动打）。

两种都是 checkpoints.Store 打的同一种 tar；R2 的搬运、列表和保留份数在 r2snap.py。
"""
import calendar
import contextlib
import json
import os
import signal
import tempfile
import threading
import time
from pathlib import Path

import checkpoints
import r2snap
import staging
from rules import Refused
from home_volume import HOME_LOCK, ROOT, VM_HEARTBEAT, require_mounted

DRAIN_TIMEOUT_S = 30     # 建检查点前等暂存队列排空的上限
SNAPSHOT_RETRY_S = 600   # 定时快照失败后的重试间隔
# R2 快照操作互斥。加锁顺序固定为先 SNAPSHOT_LOCK 后 HOME_LOCK；
# 网络传输只占 SNAPSHOT_LOCK，家目录的读写不用等上传下载。
SNAPSHOT_LOCK = threading.Lock()


def _store(directory):
    """旧心跳文件不属于环境内容，不打包。
    lost+found 是 ext4 自己的目录，同样不属于家目录内容。"""
    return checkpoints.Store(directory, "home", "home", {"home": ROOT},
                             skip=(f"home/{VM_HEARTBEAT}", "home/lost+found"))


CHECKPOINTS = _store("/export/.checkpoints")   # 导出根之外的独立卷，VM 的 NFS 挂载里看不见


def handle_checkpoints(method, path, body):
    """/checkpoints*，返回 (状态码, 对象)。"""
    if method == "POST" and path.strip("/") == "checkpoints":
        try:
            return 200, _create_drained(CHECKPOINTS, body.get("name", ""))
        except Refused as e:
            return e.code, e.obj
        except Exception as e:
            return 500, {"error": f"checkpoint operation failed: {type(e).__name__}: {e}"}
    with HOME_LOCK:
        return checkpoints.handle(CHECKPOINTS, method, path, body, restore=_restore)


def handle_snapshots(method, path, body):
    """/snapshots/r2*，返回 (状态码, 对象)。"""
    parts = path.strip("/").split("/")   # snapshots / r2 / <id> / restore
    try:
        if not r2snap.configured():
            return 503, {"error": "R2_* not configured"}
        if len(parts) == 2 and method == "GET":
            return 200, {"snapshots": r2snap.R2().list()}
        if len(parts) == 2 and method == "POST":
            return 200, _create_snapshot(body.get("name", ""), "manual")
        if len(parts) == 4 and parts[3] == "restore" and method == "POST":
            return 200, _restore_snapshot(parts[2])
    except checkpoints.NotFound as e:
        return 404, {"error": f"no such snapshot: {e}"}
    except Refused as e:
        return e.code, e.obj
    except Exception as e:
        return 500, {"error": f"snapshot operation failed: {type(e).__name__}: {e}"}
    return 404, {"error": "not found"}


def start_snapshot_schedule():
    hours = float(os.environ.get("HOME_R2_SNAPSHOT_HOURS") or 24)
    if hours <= 0 or not r2snap.configured():
        print(f"[r2snap] scheduler disabled (hours={hours:g}, "
              f"configured={r2snap.configured()})", flush=True)
        return
    threading.Thread(target=_snapshot_loop, args=(hours * 3600,), daemon=True).start()
    print(f"[r2snap] scheduler started, every {hours:g}h, keep {r2snap.KEEP}", flush=True)


def _create_drained(store, name):
    """先排空暂存队列再打包：已回 202 的写不能漏在快照外面。
    确认无 pending 与打包在同一次持锁内完成，中间插不进新写；
    等待时放开锁，读写照常。"""
    deadline = time.monotonic() + DRAIN_TIMEOUT_S
    while True:
        with HOME_LOCK:
            require_mounted()
            reason = "still pending"
            try:
                staging.apply_pending()
            except Exception as e:
                reason = f"apply failed: {type(e).__name__}: {e}"
            left = len(staging.pending())
            if not left:
                return store.create(name)
        if time.monotonic() >= deadline:
            raise Refused(409, {
                "error": f"{left} staged write(s) still pending after "
                         f"{DRAIN_TIMEOUT_S}s ({reason}); checkpoint not created",
                "pending": left})
        time.sleep(0.5)


def _restore(checkpoint_id, store=CHECKPOINTS):
    """调用方持有 HOME_LOCK，applier 在整个恢复期间停着。
    先验归档再作废排队的写：编号不存在或归档损坏时，不能白白作废它们。
    换内容期间冻结 NFS 服务进程：VM 是 hard 挂载，读写会原地等待，
    换完再放行，不会有写入落进换到一半的目录里。"""
    require_mounted()
    store.verify(checkpoint_id)
    staging.supersede_pending(checkpoint_id)
    with nfs_paused():
        return store.restore(checkpoint_id)


@contextlib.contextmanager
def nfs_paused():
    """整棵换内容的时候用，见 _restore。"""
    _signal_nfs(signal.SIGSTOP)
    try:
        yield
    finally:
        _signal_nfs(signal.SIGCONT)


def _signal_nfs(sig):
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if (proc / "comm").read_text().strip() == "ganesha.nfsd":
                os.kill(int(proc.name), sig)
        except (FileNotFoundError, ProcessLookupError):
            pass   # 列出来之后它就退出了


def _create_snapshot(name, source):
    with SNAPSHOT_LOCK, tempfile.TemporaryDirectory(prefix="r2snap-") as tmp:
        store = _store(tmp)
        meta = _create_drained(store, name)
        r2 = r2snap.R2()
        uploaded = r2.upload(store, meta, source)
        try:
            pruned = r2.prune()
        except Exception as e:   # 快照已经在桶里了，清理下次再做
            print(f"[r2snap] prune failed: {type(e).__name__}: {e}", flush=True)
        else:
            if pruned:
                print(f"[r2snap] pruned {pruned}", flush=True)
    print(f"[r2snap] uploaded {json.dumps(uploaded, ensure_ascii=False)}", flush=True)
    return uploaded


def _restore_snapshot(snapshot_id):
    with SNAPSHOT_LOCK, tempfile.TemporaryDirectory(prefix="r2snap-") as tmp:
        store = _store(tmp)
        r2snap.R2().download(store, snapshot_id)
        with HOME_LOCK:
            return _restore(snapshot_id, store)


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
                _create_snapshot("scheduled", "scheduled")
                wait = period
        except Exception as e:
            print(f"[r2snap] scheduled snapshot failed: {type(e).__name__}: {e}", flush=True)
            wait = min(SNAPSHOT_RETRY_S, period)
        time.sleep(wait)
