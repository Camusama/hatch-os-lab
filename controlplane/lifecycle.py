"""一段同伴关系的状态机：邀请 → 待确认 → 激活 → 结束。只算状态，不碰网络和文件。

    invited ──接受──▶ pending ──双方确认──▶ active ◀──隔离/恢复──▶ quarantined
       └───────────────┴───────────────────────┴──任一方结束──▶ ended ──重新邀请──▶ invited（代次 +1）

- generation（代次）：第几段关系。每次邀请 +1，从不回退，authd 的票据里写的就是它
- version（版本）：同一段关系里每变一次 +1。改状态的一方要报出自己看到的代次和版本，
  对不上说明它看的是旧的，拒绝，免得一个迟到的「断开」断掉后来新建的关系
- 过期不靠定时器：每次读到时现算
"""
import hashlib
import hmac
import secrets
import time

import pairing

INVITE_TTL_S = 7 * 24 * 3600
MAX_CODE_TRIES = 3
LIVE = ("active", "quarantined")          # 已经激活过、还没结束
UNFINISHED = ("invited", "pending")
SIDES = ("inviter", "invitee")
HISTORY_KEPT = 20
# 不对外给的字段：随机数和口令的哈希
PRIVATE = ("inviter_nonce", "invitee_nonce", "invite_hash", "invitee_hash", "code_tries")


class Rejected(Exception):
    """这一步现在不能走。category 给程序看，code 是 HTTP 状态码。"""

    def __init__(self, category, code=409):
        super().__init__(category)
        self.category, self.code = category, code


def stamp(now):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def holds(token, expected_hash):
    """出示的口令对不对得上存的哈希；没存 = 一律不对。"""
    return bool(token and expected_hash) and hmac.compare_digest(_hash(str(token)), expected_hash)


def migrated(old):
    """状态机上线前就写死的同伴：迁成已激活、代次 1。已经迁过的原样返回。"""
    if "generation" in old:
        return old
    return {**old, "generation": 1, "version": 1, "confirmed": list(SIDES),
            "activated_at": old["created_at"], "history": []}


def settled(record, now):
    """到期还没激活的邀请，算已结束。"""
    if record["status"] in UNFINISHED and now >= record["expires_at"]:
        return ended(record, "invite_expired", now)
    return record


def invited(old, connection, peer, now):
    """发一封新邀请，返回 (新记录, 邀请串)。邀请串只在这里出现一次，记录里只留口令的哈希。"""
    if old and old["status"] != "ended":
        raise Rejected("already_connected" if old["status"] in LIVE else "already_invited")
    generation = old["generation"] + 1 if old else 1
    token, nonce = secrets.token_hex(16), pairing.new_nonce()
    record = {"id": connection, "peers": [peer, "user"], "status": "invited",
              "generation": generation, "version": 1, "created_at": stamp(now),
              "expires_at": int(now) + INVITE_TTL_S, "confirmed": [], "tickets_issued": 0,
              "history": _with_past(old), "code_tries": 0,
              "inviter_nonce": nonce, "invite_hash": _hash(token)}
    invite = pairing.pack_invite({
        "token": token, "connection": connection, "generation": generation,
        "commitment": pairing.commitment_of(connection, generation, nonce),
        "expires_at": record["expires_at"]})
    return record, invite


def _with_past(old):
    if not old:
        return []
    past = {k: old.get(k) for k in ("generation", "created_at", "activated_at", "ended_at", "end_reason")}
    return [*old["history"], past][-HISTORY_KEPT:]


def accepted(record, invitee_nonce):
    """被邀方接受：邀请当场作废（只能用一次），换给它一把这段关系专用的口令。
    返回 (新记录, 口令)。口令证明「我是被邀的那一方」，之后确认和结束都要出示。"""
    if record["status"] != "invited":
        raise Rejected("invite_used_or_over")
    if not isinstance(invitee_nonce, str) or len(invitee_nonce) < 32:
        raise Rejected("bad_nonce", 400)
    side_token = secrets.token_hex(24)
    record = _next(record, status="pending", invitee_nonce=invitee_nonce, invitee_hash=_hash(side_token))
    del record["invite_hash"]
    return record, side_token


def code_of(record):
    """邀请方这一侧看到的短码；不在待确认阶段就没有。"""
    if record["status"] != "pending":
        return None
    return pairing.short_code(record["id"], record["generation"],
                              record["inviter_nonce"], record["invitee_nonce"])


def confirmed(record, side, code, now):
    """一方核对过短码、确认。code 是它从对方那里听来 / 自己算出的短码。
    对不上不确认；连错 MAX_CODE_TRIES 次整段作废。两方都确认了，状态才是 active。"""
    if record["status"] != "pending":
        raise Rejected("not_pending")
    if not pairing.same_code(code, code_of(record)):
        tries = record["code_tries"] + 1
        if tries >= MAX_CODE_TRIES:
            return ended(record, "code_mismatch", now)
        return _next(record, code_tries=tries)
    if side in record["confirmed"]:
        return record
    both = [*record["confirmed"], side]
    if len(both) < len(SIDES):
        return _next(record, confirmed=both)
    record = _next(record, confirmed=both, status="active", activated_at=stamp(now))
    return _without_pairing(record)


def ended(record, reason, now):
    if record["status"] == "ended":
        raise Rejected("already_ended")
    record = _without_pairing(_next(record, status="ended", ended_at=stamp(now), end_reason=reason))
    record.pop("invitee_hash", None)
    return record


def switched(record, status):
    """隔离 / 恢复：只在激活之后有意义，代次不变。重复点不算变化。"""
    if record["status"] not in LIVE:
        raise Rejected("not_active")
    return record if record["status"] == status else _next(record, status=status)


def given_side_token(record):
    """老同伴没走过邀请，手里没有自己那一侧的口令；主人可以补发一把，它才能自己结束。只补一次。"""
    if record["status"] not in LIVE or "invitee_hash" in record:
        raise Rejected("side_token_exists_or_not_active")
    side_token = secrets.token_hex(24)
    return _next(record, invitee_hash=_hash(side_token)), side_token


def check_generation(record, generation):
    if type(generation) is not int:
        raise Rejected("generation_required", 400)
    if generation != record["generation"]:
        raise Rejected("stale_generation")


def check_seen(record, generation, version):
    """改状态的一方看到的，必须就是现在这段关系的现在这个版本。"""
    check_generation(record, generation)
    if type(version) is not int:
        raise Rejected("version_required", 400)
    if version != record["version"]:
        raise Rejected("stale_version")


def public(record):
    view = {k: v for k, v in record.items() if k not in PRIVATE}
    code = code_of(record)
    return {**view, "code": code} if code else view


def _next(record, **changes):
    return {**record, **changes, "version": record["version"] + 1}


def _without_pairing(record):
    """配对用的随机数和计数，激活或结束后就没用了。"""
    return {k: v for k, v in record.items()
            if k not in ("inviter_nonce", "invitee_nonce", "invite_hash", "code_tries", "expires_at")}
