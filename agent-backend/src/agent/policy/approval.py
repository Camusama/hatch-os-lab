"""审批裁决（无 I/O，只用标准库）：等级 + 动作性质 + 批过没有 → 放行 / 问主人 / 拒绝。

编排层（agent/policy/gate.py）和 sentinel 用同一份：
  agent-backend/src/agent/policy/approval.py  与  services/sentinel/approval.py
必须逐字相同，tests/contract_tests.py 比对，改一处要同时改另一处。

三条规矩：
  - 查不到等级或批文（传 None）就拒绝，不猜；
  - 不认识的等级按 sealed，不认识的性质按 external；
  - 批文按内容哈希认，哈希的原文格式只在 action_content 这里定义。
"""
import hashlib
import json

LEVELS = ("full", "approve-for-me", "ask", "sealed")   # 由松到严，顺序有含义
DEFAULT_LEVEL = "approve-for-me"                       # 库读得到、但没有任何一行时

# 动作的性质，由轻到重：
#   read      只读
#   internal  只动本系统自己的登记（派任务、查进度、改严等级），不碰用户的文件、机器和外部
#   additive  只新增一份、不改现有内容（建存档）：ask 档不问，sealed 档照样不许
#   write     会改用户的文件或机器
#   external  会对外发出东西（消息、电话、网络请求、登录）
#   host      直接在主人的电脑上跑，没有沙箱兜底：不管哪一档，没批过的都要先问，full 也不例外
EFFECTS = ("read", "internal", "additive", "write", "external", "host")

# 动作 → 性质（sentinel 与 agent/compute/vmops.py 用）；表里没有的按 external
ACTION_EFFECTS = {
    **dict.fromkeys(("infer", "safety", "verify_proof", "verify_ticket", "verify_generation", "sandbox_skills",
                     "sandbox_files", "sandbox_journal", "sandbox_sessions", "sandbox_processes",
                     "sandbox_checkpoint_list", "home_checkpoint_list"), "read"),
    **dict.fromkeys(("sandbox_checkpoint_create", "home_checkpoint_create"), "additive"),
    **dict.fromkeys(("sandbox_exec", "sandbox_skill_save", "sandbox_skill_run",
                     "sandbox_checkpoint_restore", "sandbox_checkpoint_delete",
                     "home_checkpoint_restore", "home_checkpoint_delete",
                     "vm_fork", "vm_fork_drop"), "write"),
    "host_exec": "host",
}


# 批文（approved_commands 的一行）还算不算数，以及过一道关怎么记账。编排层和 sentinel 各连各的库连接，语句只有这一份。
# 「只这一次」在每道关各能过一次：两道关共用一次的话，第二道会把自己人拦下。
GRANT_LIVE = "revoked_at is null and (expires_at is null or expires_at > now())"
SPEND_GRANT = ("update approved_commands set spent = case when scope = 'once' then spent || %s::text else spent end "
               "where id = %s and cmd_sha256 = %s "
               f"and {GRANT_LIVE} and (scope <> 'once' or not (%s = any(spent))) returning 1")


def spend_args(grant_id, digest, gate):
    return gate, grant_id, digest, gate


def normalize(level):
    """None = 没查到，原样留着；写了不认识的值按 sealed：配置写错宁可停。"""
    return level if level is None or level in LEVELS else "sealed"


def decide(level, effect, approved=False):
    """返回 (verdict, reason)，verdict 是 allow / ask / deny。approved：True 批过、False 没批过、None 查不到。"""
    if effect in ("read", "internal"):
        return "allow", "effect"
    level = normalize(level)
    if level is None:
        return "deny", "level_unavailable"
    if level == "sealed":
        return "deny", "sealed"
    if effect != "host" and (level != "ask" or effect == "additive"):
        return "allow", "level"
    if approved is None:
        return "deny", "approval_unavailable"
    return ("allow", "exempt") if approved else ("ask", "needs_approval")


def decide_call(level, allowed_actions, action, approved=False):
    """一个调用方要做一个动作：先看它是不是被整个封住，再看范围，最后按性质裁决。
    sentinel 和 VM 执行层（agent/compute/vmops.py）走的是同一个函数。"""
    if normalize(level) == "sealed":
        return "deny", "sealed"
    if action not in allowed_actions:
        return "deny", "scope"
    return decide(level, ACTION_EFFECTS.get(action, "external"), approved)


def is_loosening(old, new):
    """从 old 改到 new 是不是放宽。查不到现在的等级时按放宽算。"""
    if old is None:
        return True
    return LEVELS.index(normalize(new)) < LEVELS.index(normalize(old))


COMMAND_DEFAULT_S, COMMAND_MAX_S = 15, 120   # 一条命令跑多久。沙箱、edge 各有一份同样的数，tests/services_tests.py 比对


def command_timeout(payload):
    try:
        return max(1, min(int(payload.get("timeout", COMMAND_DEFAULT_S)), COMMAND_MAX_S))
    except (TypeError, ValueError):
        return COMMAND_DEFAULT_S


def action_content(action, payload, env="main"):
    """批文哈希的原文。命令与技能带 env：在一个环境里批过，换个环境要重新批。
    时限不是默认的也写进去：批的是跑 15 秒，不等于批了跑两分钟。"""
    if action in ("sandbox_exec", "host_exec"):
        limit = command_timeout(payload)
        longer = "" if limit == COMMAND_DEFAULT_S else f" timeout={limit}"
        return f"[env={env}{longer}] {payload.get('cmd', '')}"
    if action == "sandbox_skill_run":
        return f"[env={env}] skill {payload.get('name', '')} {payload.get('args', '')}"
    if action.endswith("_checkpoint_restore"):
        return f"{action.split('_', 1)[0]} {payload.get('checkpoint_id', '')}"
    if action == "vm_fork":
        return f"fork_sandbox {payload.get('name', '')} {payload.get('checkpoint', '')}"
    if action == "vm_fork_drop":
        return f"drop_fork {payload.get('fork_id', '')}"
    prefix = f"[env={env}] " if action.startswith("sandbox_") else ""
    return prefix + action + " " + json.dumps(payload, ensure_ascii=False, sort_keys=True)


def digest(content):
    return hashlib.sha256(content.encode()).hexdigest()
