"""家目录的写入队列：先登记、再按到达顺序落盘。

存储层自己常驻，计算那台 VM 开没开都照样落盘，写完就读得到。落盘前若给了 expected_sha256
且与现文件不符 → 标 conflict，绝不覆盖。登记先落在导出区之外：盘没挂上或服务中途重启，这次写也不丢。

本模块的函数都要求调用方拿着 HOME_LOCK（apply_loop 自己拿）。
"""
import hashlib
import json
import os
import time
from pathlib import Path

from home_volume import HOME_LOCK, home_mounted, safe_path

STAGED = Path("/export/.staged")
STAGED.mkdir(parents=True, exist_ok=True)
APPLY_EVERY_S = 3


def _next_ms():
    """登记号的时间部分：总比已有的都大，同一毫秒内的两次、时钟往回拨都不会乱序。"""
    newest = max((int(f.name.split("-")[0]) for f in STAGED.glob("*-*.json")), default=0)
    return max(int(time.time() * 1000), newest + 1)


def enqueue(rel, content, expected_sha256):
    """排队一次写入，返回登记号。文件名顺序就是入队顺序，所以编号要在锁内取。"""
    staged_id = f"{_next_ms()}-{os.urandom(3).hex()}"
    _save(STAGED / f"{staged_id}.json",
          {"id": staged_id, "path": rel, "content": content,
           "expected_sha256": expected_sha256,
           "staged_at": time.time(), "status": "pending"})
    return staged_id


def records():
    """所有暂存记录，(文件, 内容)，按入队顺序。"""
    out = []
    for f in sorted(STAGED.glob("*.json")):
        try:
            out.append((f, json.loads(f.read_text())))
        except Exception:
            pass   # 坏掉的一条不挡后面的
    return out


def pending():
    return [(f, rec) for f, rec in records() if rec.get("status") == "pending"]


def supersede_pending(checkpoint_id):
    """恢复检查点前：排队的写属于被回滚掉的时间段，永不落盘。"""
    for f, rec in pending():
        rec["status"] = "superseded"
        rec["superseded_by"] = checkpoint_id
        _save(f, rec)


def apply_pending():
    """落盘所有排着的，返回 {登记号: 新状态}。盘没挂上就什么都不做，留在队列里。"""
    done = {}
    if not home_mounted():
        return done
    for f, rec in pending():
        rec["status"] = _apply(rec)
        if rec["status"] == "applied":
            rec["applied_at"] = time.time()
        _save(f, rec)
        done[rec["id"]] = rec["status"]
    return done


def apply_loop():
    while True:
        try:
            with HOME_LOCK:
                apply_pending()
        except Exception as e:
            print(f"[homeapi] applier error: {e}", flush=True)
        time.sleep(APPLY_EVERY_S)


def _apply(rec):
    """落盘一条，返回它的新状态。"""
    target = safe_path(rec["path"])
    if target is None:
        return "rejected-path"
    expected = rec.get("expected_sha256")
    if expected is not None:
        current = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
        if current != expected:
            return "conflict"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".staged-tmp")
    tmp.write_text(rec["content"])
    tmp.replace(target)
    return "applied"


def _save(f: Path, rec: dict):
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False))
    tmp.replace(f)
