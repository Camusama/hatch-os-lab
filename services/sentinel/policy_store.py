"""执法用的策略：每个调用方的权限范围（scope）与审批等级，从托管 PG 定时刷新到内存。

云形态下系统状态住在数据库里，执法读库不读文件。每次刷新成功把快照原子写进
/state/policy-cache.json；重启时 PG 不可达先用快照，快照也没有才用引导文件 policy.json。
等级（approval_levels）与范围（grants）同一次刷新、同一份快照。
"""
import json
import os
import time

import approval
from storage import STATE_DIR, pg

CACHE_PATH = os.path.join(STATE_DIR, "policy-cache.json")
LEVELS_MAX_AGE_S = 30   # 超过这么久没刷新成功，等级就算「查不到」

with open(os.path.join(os.path.dirname(__file__), "policy.json")) as f:
    BOOTSTRAP_POLICY = json.load(f)

# 当前生效的一份；levels_at 是等级上次从库里读到的时刻（单调钟），None = 还没读到过
CURRENT = {"policy": BOOTSTRAP_POLICY, "source": "file-bootstrap",
            "levels": {}, "levels_source": "builtin-default", "levels_at": None}


def scope_of(caller):
    return CURRENT["policy"].get(caller, {})


def caller_level(caller):
    """caller 的生效等级：caller:<name> 行 → default 行 → 内置默认。
    库里太久读不到就返回 None（查不到），由 approval.decide 按拒绝处理。"""
    at = CURRENT["levels_at"]
    if at is None or time.monotonic() - at > LEVELS_MAX_AGE_S:
        return None
    levels = CURRENT["levels"]
    return approval.normalize(
        levels.get(f"caller:{caller}", levels.get("default", approval.DEFAULT_LEVEL)))


def refresh():
    """从 PG 读一份新的；失败就沿用上一份。"""
    try:
        policy, levels = _read_pg()
    except Exception as e:
        print(f"[policy] PG refresh failed, keeping last: {e}", flush=True)
        return
    if CURRENT["levels_source"] != "pg" or CURRENT["levels"] != levels:
        print(f"[policy] source=pg levels_source=pg levels={json.dumps(levels)}",
              flush=True)
    CURRENT.update(policy=policy, source="pg", levels=levels, levels_source="pg",
                    levels_at=time.monotonic())
    _write_cache(policy, levels)


def load_cache():
    """启动时 PG 不可达才用：读上次的快照。不动 levels_at，等级仍算「查不到」。"""
    if not os.path.exists(CACHE_PATH):
        return
    try:
        with open(CACHE_PATH) as f:
            snapshot = json.load(f)
        if isinstance(snapshot.get("levels"), dict):
            CURRENT.update(policy=snapshot["policy"], source="cache",
                            levels=snapshot["levels"], levels_source="cache")
        else:   # 分级之前写下的旧快照：整个文件就是 policy
            CURRENT.update(policy=snapshot, source="cache")
    except Exception as e:   # 快照坏了就继续用引导文件
        print(f"[policy] cache unreadable, using bootstrap file: {e}", flush=True)


def _read_pg():
    policy = {}
    with pg() as c:
        for caller, action, target in c.execute(
                "select caller, action, target from grants"):
            scope = policy.setdefault(caller, _empty_scope())
            if action == "allowed_action":
                scope["allowed_actions"].append(target)
            elif action == "may_message":
                scope["may_message"].append(target)
        quarantined = {peer for _alias, peer, status in c.execute(
            "select alias, peer, status from connections")
            if status != "active"}
        levels = {subject: level for subject, level in c.execute(
            "select subject, level from approval_levels "
            "where subject = 'default' or left(subject, 7) = 'caller:'")}
    for peer in quarantined:   # 隔离即时生效：连接不是 active 的，权限一律清空
        policy[peer] = _empty_scope()
    return policy, levels


def _empty_scope():
    return {"allowed_actions": [], "may_message": []}


def _write_cache(policy, levels):
    try:
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"policy": policy, "levels": levels}, f)
        os.replace(tmp, CACHE_PATH)
    except Exception as e:   # 快照只是重启时的后备，写不成不影响执法
        print(f"[policy] cache write failed: {e}", flush=True)
