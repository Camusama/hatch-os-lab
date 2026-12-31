"""本机连接器：配对、撤销、审计，以及命令编号和状态（docs/local-connector.md）。

连接器是跑在用户 Mac 上的独立进程，主动连出来；后台有好几个副本，它连到哪个都行，所以交接全在库里。
命令的状态只往前走：sent 已发出 → started 已开始 → done 已结束 / unknown 结果不明。
每一步都是带条件的一条 update，同时来的只有一个成；没有任何一处会把命令重新发出去。
"""
import json
import secrets
import uuid

from agent.common import db
from agent.connector import link_rules as rules
from agent.policy import grants

UNKNOWN = "结果不明：命令已经开始，但没有收到结果，不知道跑没跑完。没有自动重跑。"
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # 去掉看着像的


class Refused(Exception):
    """不许，原因直接给人看。"""


def _audit(c, event: str, node_id: str | None = None, invoke_id: str | None = None, detail: str = "") -> None:
    c.execute("insert into connector_audit (event, node_id, invoke_id, detail) values (%s, %s, %s, %s)",
              (event, node_id, invoke_id, detail[:300]))


# ------------------------------------------------------------------ 配对与撤销
def new_code() -> dict:
    """主人在设置页点的：给一个一次性配对码，之前没用掉的作废。库里只存哈希。"""
    code = "".join(secrets.choice(_ALPHABET) for _ in range(12))
    with db.connect() as c:
        if c.execute("select 1 from connector_nodes where status='paired'").fetchone():
            raise Refused("已经配对了一台。要换一台，先撤销现在这台")
        c.execute("update connector_codes set used_at=now() where used_at is null")
        c.execute("insert into connector_codes (code_sha256, expires_at) values (%s, now() + make_interval(mins => %s))",
                  (rules.digest(code), rules.CODE_MINUTES))
        _audit(c, "code_created")
    return {"code": code, "minutes": rules.CODE_MINUTES}


def pair(code: str, node_id: str, display_name: str) -> str:
    """用配对码换这台电脑自己的口令。码先核销再看别的：试过一次就没了。"""
    token = secrets.token_urlsafe(32)
    with db.connect() as c:
        good = c.execute("update connector_codes set used_at=now() where code_sha256=%s and used_at is null "
                         "and expires_at > now() returning 1", (rules.digest(code.strip().upper()),)).fetchone()
        if good:
            made = c.execute("insert into connector_nodes (node_id, token_sha256, display_name) values (%s, %s, %s) "
                             "on conflict do nothing returning 1", (node_id, rules.digest(token), display_name[:80])).fetchone()
            _audit(c, "paired" if made else "pair_refused", node_id, detail=display_name if made else "已经有一台配对着")
        else:
            made = None
            _audit(c, "pair_refused", detail="配对码不对、用过或过期")
    if not good:
        raise Refused("配对码不对、已经用过，或者过期了。请在设置页重新生成一个")
    if not made:
        raise Refused("已经配对了一台，先在设置页撤销它")
    return token


def revoke() -> bool:
    """主人撤销配对。没开始的命令取消；已经开始的叫停，但停在哪一步不知道，如实记成结果不明。"""
    with db.connect() as c:
        row = c.execute("update connector_nodes set status='revoked', revoked_at=now() where status='paired' "
                        "returning node_id").fetchone()
        c.execute("update connector_codes set used_at=now() where used_at is null")
        if not row:
            return False
        c.execute("update connector_invokes set status='done', ok=false, ended_at=now(), "
                  "error='没有执行：配对已撤销' where node_id=%s and status='sent'", row)
        c.execute("update connector_invokes set status='unknown', ended_at=now(), "
                  "error='结果不明：跑到一半时配对被撤销，已叫停，不知道停在哪一步。没有自动重跑。' "
                  "where node_id=%s and status='started'", row)
        _audit(c, "revoked", row[0])
    return True


def identify(token: str) -> tuple[str, bool] | None:
    """口令 → (node_id, 配对还有效没有)；不认识返回 None。"""
    with db.connect(autocommit=True) as c:
        row = c.execute("select node_id, status='paired' from connector_nodes where token_sha256=%s",
                        (rules.digest(token),)).fetchone()
    return row and (row[0], row[1])


def node() -> dict | None:
    """现在配对着的那台。"""
    with db.connect(autocommit=True) as c:
        row = c.execute("select node_id, display_name, platform, version, commands, problem, paired_at, last_seen, "
                        "extract(epoch from now() - last_seen) from connector_nodes where status='paired'").fetchone()
    if not row:
        return None
    return {"node_id": row[0], "name": row[1], "platform": row[2], "version": row[3], "commands": sorted(row[4]),
            "problem": row[5], "paired_at": row[6].isoformat(), "last_seen": row[7] and row[7].isoformat(),
            "silent_s": None if row[8] is None else float(row[8])}


def overview() -> dict:
    """设置页要看的：配对的是哪台、在不在线、最近的命令和审计。"""
    now = node()
    with db.connect(autocommit=True) as c:
        invokes = c.execute("select id, command, params->>'command', status, ok, error, sent_at from connector_invokes "
                            "order by sent_at desc limit 10").fetchall()
        audit = c.execute("select ts, event, detail from connector_audit order by id desc limit 20").fetchall()
    return {"node": now, "reason": rules.not_ready(now),
            "invokes": [{"id": i, "command": k, "detail": d, "status": s, "ok": ok, "error": e, "at": at.isoformat()}
                        for i, k, d, s, ok, e, at in invokes],
            "audit": [{"at": at.isoformat(), "event": e, "detail": d} for at, e, d in audit]}


# ------------------------------------------------------------------ 连接器那一侧
def register(node_id: str, params: dict) -> None:
    """登记它有哪些命令。它没在跑的「已开始」都是上次断线留下的：结果不明。"""
    running = [str(x) for x in params.get("running") or []]
    with db.connect() as c:
        c.execute("update connector_nodes set platform=%s, version=%s, commands=%s, problem=%s, last_seen=now() "
                  "where node_id=%s and status='paired'",
                  (str(params.get("platform", ""))[:40], str(params.get("version", ""))[:40],
                   json.dumps(params.get("commands_v2") or {}), str(params.get("problem") or "")[:300] or None, node_id))
        for (invoke_id,) in c.execute(
                "update connector_invokes set status='unknown', error=%s, ended_at=now() where node_id=%s "
                "and status='started' and not (id = any(%s)) returning id", (UNKNOWN, node_id, running)).fetchall():
            _audit(c, "unknown", node_id, invoke_id, "连接器重新连上，这条已经不在跑")
        _audit(c, "registered", node_id, detail=f"还在跑 {len(running)} 条")


def take(c, node_id: str, free: int) -> list[dict] | None:
    """领命令，每条只发给它一次。None = 配对已撤销。c 是调用方一直开着的自动提交连接。"""
    if not c.execute("update connector_nodes set last_seen=now() where node_id=%s and status='paired' returning 1",
                     (node_id,)).fetchone():
        return None
    rows = c.execute(
        "update connector_invokes set delivered_at=now() where id in (select id from connector_invokes "
        "where node_id=%s and status='sent' and delivered_at is null order by sent_at limit %s for update skip locked) "
        "returning id, command, params, timeout_ms, content_sha256",
        (node_id, max(0, min(int(free), rules.MAX_CONCURRENT)))).fetchall()
    return [{"method": "link.invoke", "id": i, "command": k, "params": p, "timeout_ms": t, "approved_sha256": sha}
            for i, k, p, t, sha in rows]


def start(node_id: str, invoke_id: str, sha: str) -> str | None:
    """连接器真正动手前的最后一次核对：配对还在、哈希对得上、批文还有效。过了就记成已开始，返回 None；否则返回原因。"""
    with db.connect() as c:
        # 锁住配对那一行：和撤销排队，不会一边撤销一边开始
        paired = c.execute("select 1 from connector_nodes where node_id=%s and status='paired' for update", (node_id,)).fetchone()
        row = c.execute("select command, content_sha256, grant_id from connector_invokes where id=%s and node_id=%s "
                        "and status='sent' for update", (invoke_id, node_id)).fetchone()
        if not row:
            return "这条命令已经取消，或者已经开始过"
        command, want, grant_id = row
        why = ("配对已撤销" if not paired else "内容和批准的不一样" if sha != want else
               None if command in rules.READ_ONLY or grants.spend(c, grant_id, want, "connector") else
               "没有有效的批准（可能刚被撤销，或已过期）")
        if why:
            c.execute("update connector_invokes set status='done', ok=false, error=%s, ended_at=now() where id=%s",
                      (f"没有执行：{why}", invoke_id))
        else:
            c.execute("update connector_invokes set status='started', started_at=now() where id=%s", (invoke_id,))
        _audit(c, "refused" if why else "started", node_id, invoke_id, why or command)
    return why


def finish(node_id: str, invoke_id: str, ok: bool, payload: dict | None, error: str | None) -> bool:
    """收结果。已经判成结果不明的不改回来：主对话当时听到的就是不明，只在审计里补一笔。"""
    with db.connect() as c:
        done = c.execute("update connector_invokes set status='done', ok=%s, payload=%s, error=%s, ended_at=now() "
                         "where id=%s and node_id=%s and status='started' returning 1",
                         (ok, json.dumps(payload) if payload is not None else None, error, invoke_id, node_id)).fetchone()
        _audit(c, "finished" if done else "late_result", node_id, invoke_id, "" if ok else str(error))
    return bool(done)


# ------------------------------------------------------------------ 后台那一侧
def sent_before(call_key: str) -> str | None:
    """同一次调用已经发出去过的那条的编号。"""
    with db.connect(autocommit=True) as c:
        row = c.execute("select id from connector_invokes where call_key=%s", (call_key,)).fetchone()
    return row and row[0]


def send(command: str, params: dict, timeout_ms: int, *, grant_id: int | None, thread_id: str, call_key: str) -> str:
    """把一条命令排上，返回编号。同一次调用重跑时返回原来那条，不发第二遍。"""
    if rules.message_size(params) > rules.MAX_MESSAGE_BYTES - 1024:
        raise Refused("命令太长，单条消息不能超过 256 KB")
    if earlier := sent_before(call_key):   # 先认出来再看在不在线：已经发过的，掉线了也不能说成「没有执行」
        return earlier
    now = node()
    why = rules.not_ready(now)
    if why:
        raise Refused(why)
    if command not in now["commands"]:
        raise Refused(f"连接器没有 {command} 这个命令")
    sha = rules.digest(rules.content_of(command, params))
    with db.connect() as c:
        row = c.execute(
            "insert into connector_invokes (id, node_id, call_key, command, params, timeout_ms, content_sha256, grant_id, "
            "thread_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (call_key) do nothing returning id",
            (uuid.uuid4().hex, now["node_id"], call_key, command, json.dumps(params),
             max(1, min(timeout_ms, rules.MAX_TIMEOUT_MS)), sha, grant_id, thread_id or None)).fetchone()
        if row:
            _audit(c, "sent", now["node_id"], row[0], command)
        else:
            row = c.execute("select id from connector_invokes where call_key=%s", (call_key,)).fetchone()
    return row[0]


def look(c, invoke_id: str) -> dict:
    """看一眼这条命令，该取消的取消、该判不明的判不明。"""
    status, ok, payload, error, waited, silent, timeout_ms = c.execute(
        "select i.status, i.ok, i.payload, i.error, extract(epoch from now() - coalesce(i.started_at, i.sent_at))::float, "
        "coalesce(extract(epoch from now() - n.last_seen), 1e9)::float, i.timeout_ms "
        "from connector_invokes i join connector_nodes n using (node_id) where i.id=%s", (invoke_id,)).fetchone()
    verdict = rules.lost(status, waited, silent, timeout_ms / 1000)
    if verdict:
        cancelled = "没有执行：连接器一直没有开始，已取消"
        new, text = ("done", cancelled) if verdict == "cancel" else ("unknown", UNKNOWN)
        # 条件里带着刚才看到的状态：这一瞬间它开始了或结束了，就以那边为准，下一眼再看
        if c.execute("update connector_invokes set status=%s, ok=false, error=%s, ended_at=now() where id=%s and status=%s "
                     "returning 1", (new, text, invoke_id, status)).fetchone():
            _audit(c, "cancelled" if verdict == "cancel" else "unknown", None, invoke_id, text)
            status, ok, error = new, False, text
    return {"status": status, "ok": ok, "payload": payload, "error": error}
