"""批文：存在 PG 的 approvals 表里，按内容哈希登记，用一次就核销。

PG 不可用时这里的函数都会抛出，调用方必须拒绝（fail-closed），不回落到本地文件。
"""
import json
import os

from storage import STATE_DIR, pg

LEGACY_PATH = os.path.join(STATE_DIR, "approvals.json")


def register(digest, payload, decision, to, caller, decided_by):
    """登记一次决定。重新批准同一内容 = 一张新批文（used 归零）；
    拒绝只改 decision，会让还没用掉的旧批文失效。"""
    with pg() as c:
        c.execute(
            "insert into approvals (hash, payload, decision, caller, to_target, decided_by) "
            "values (%s, %s, %s, %s, %s, %s) "
            "on conflict (hash) do update set decision = excluded.decision, "
            "caller = excluded.caller, to_target = excluded.to_target, "
            "decided_by = excluded.decided_by, created_at = now(), "
            "used = case when excluded.decision = 'approve' then false "
            "else approvals.used end, "
            "used_at = case when excluded.decision = 'approve' then null "
            "else approvals.used_at end",
            (digest, payload, decision, caller, to, decided_by))


def spend(digest, caller, to):
    """核销批文，返回 "ok" / "none"（没有或用过了）/ "binding"（有，但不是批给这一方的）。
    判定与置位是同一条 UPDATE，并发的两次发送由行锁排队，只有一个能看到 used=false。
    函数返回时事务已提交；提交前出任何错都会抛出，调用方不得投递。"""
    with pg() as c:
        spent = c.execute(
            "update approvals set used = true, used_at = now() "
            "where hash = %s and used = false and decision = 'approve' "
            "and (caller is null or caller = %s) and to_target = %s "
            "returning hash", (digest, caller, to)).fetchone()
        if spent:
            return "ok"
        live = c.execute(
            "select 1 from approvals where hash = %s and used = false "
            "and decision = 'approve'", (digest,)).fetchone()
        return "binding" if live else "none"


def command_approved(digest):
    """主人批过这条命令没有。现查不走快照：编排层刚写进去的批准，下一毫秒就要认得。"""
    with pg() as c:
        return c.execute("select 1 from approved_commands where cmd_sha256 = %s",
                         (digest,)).fetchone() is not None


_legacy_done = False


def import_legacy():
    """一次性迁移：把旧 approvals.json 里没用过的批文导入 PG，文件原样留着。
    PG 不可达时留到下个刷新周期再试。"""
    global _legacy_done
    if _legacy_done:
        return
    if not os.path.exists(LEGACY_PATH):
        _legacy_done = True
        return
    try:
        with open(LEGACY_PATH) as f:
            pending = [(digest, record) for digest, record in json.load(f).items()
                       if not record.get("used")]
    except (ValueError, OSError, AttributeError) as e:
        print(f"[approvals] legacy file unreadable, skipped: {e}", flush=True)
        _legacy_done = True
        return
    try:
        imported = _insert_missing(pending)
    except Exception as e:
        print(f"[approvals] legacy import failed, will retry: {e}", flush=True)
        return
    _legacy_done = True
    for digest in imported:
        print(f"[approvals] imported legacy approval {digest}", flush=True)
    print(f"[approvals] legacy import done: unused_in_file={len(pending)} "
          f"imported={len(imported)}", flush=True)


def _insert_missing(pending):
    """on conflict do nothing 是关键：文件里永远写着 used=false，若重启时覆盖
    PG 的行，已核销的批文就会复活。返回真正导入的哈希。"""
    imported = []
    with pg() as c:
        for digest, record in pending:
            if c.execute(
                    "insert into approvals (hash, payload, decision, caller, "
                    "to_target, decided_by) "
                    "values (%s, %s, 'approve', %s, %s, 'legacy-import') "
                    "on conflict (hash) do nothing returning hash",
                    (digest, record.get("payload", ""), record.get("caller"),
                     record.get("to", "user"))).fetchone():
                imported.append(digest)
    return imported
