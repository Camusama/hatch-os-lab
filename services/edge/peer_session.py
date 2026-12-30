"""和 peer 的加密会话：握手一次，之后每次问答走密文帧。算法见 transport.py。"""
import hashlib
import hmac
import json
import threading
import time

import transport
from upstream import AUTHD, PEERS, UpstreamDenied, call, sign

TICKET_SPARE_S = 20   # 准入票剩余时间不到这么多就重新领

BUSY_WAIT_S = 10      # 前面的问题还没答完时最多等这么久，和单次提问的时限一样

_sessions = {}  # peer 名 -> 已建立的会话 {"ask_key", "reply_key", "session_id", "generation", "seq"（发）, "rseq"（收）}
_tickets = {}   # 连接名 -> 准入票缓存（到期前复用）
_locks = {name: threading.Lock() for name in PEERS}


def ask(name, text):
    """问 peer 一句话，返回给调用方的整个对象。同一个 peer 一次只问一句：
    取序号、加密、发送、收回答要一口气做完，peer 只收正好下一号的帧，乱序会被当成重放。"""
    if not _locks[name].acquire(timeout=BUSY_WAIT_S):
        raise UpstreamDenied(503, {"error": f"{name} is still answering an earlier question"})
    try:
        _drop_if_older(name)
        if name not in _sessions:
            _handshake(name)
        try:
            reply = _exchange(name, text)
        except (UpstreamDenied, ConnectionResetError) as e:
            if isinstance(e, UpstreamDenied) and e.code != 403:
                raise
            # peer 重启过（含休眠后被唤醒）、会话没了：重新握手再试一次。
            # peer 对不认识的会话是静默断连，不是回 403，所以两种都要认
            _handshake(name)
            reply = _exchange(name, text)
    finally:
        _locks[name].release()
    return {f"{name}_reply": reply, "via": "peer-transport(encrypted) -> sentinel -> hostsvc"}


def _drop_if_older(name):
    """关系断开过再连上，就是新的一代：上一代的会话和票都不能接着用。
    连接不在激活状态时 authd 会拒绝，原样抛给调用方。"""
    connection = f"{name}-link"
    try:
        now = call(AUTHD + "/generation", {"connection": connection})["generation"]
    except UpstreamDenied:
        _forget(name)
        raise
    for held in (_sessions.get(name), _tickets.get(connection)):
        if held and held["generation"] != now:
            _forget(name)


def _forget(name):
    _sessions.pop(name, None)
    _tickets.pop(f"{name}-link", None)


def _exchange(name, text):
    """一问一答。会话先取出来，全程顺利才放回去：中途哪一步失败，都说不准对方收没收到，
    这套密钥和序号就不再用，下次重新握手。"""
    session = _sessions.pop(name)
    frame = transport.aead_encrypt(session["ask_key"], session["seq"],
                                   json.dumps({"text": text}).encode())
    answer = call(PEERS[name] + "/transport/msg",
                  {"session_id": session["session_id"], "frame": frame})["frame"]
    if int(answer["seq"]) != session["rseq"]:
        raise UpstreamDenied(502, {"error": "reply sequence mismatch"})
    reply = json.loads(transport.aead_decrypt(session["reply_key"], answer))["reply"]
    session["seq"] += 1
    session["rseq"] += 1
    _sessions[name] = session
    return reply


def _handshake(name):
    """出示准入票和 authd 签的证明，换来会话密钥；对方回的 MAC 证明它也算出了同样的两把。"""
    connection = f"{name}-link"
    priv, pub = transport.new_ephemeral()
    nonce_i = transport.new_nonce()
    ticket = _get_ticket(connection)
    relation = transport.relation_of(connection, ticket["generation"])
    proof = sign(f"{relation}|{pub}|{nonce_i}", connection)
    hello = call(PEERS[name] + "/transport/hello",
                 {"connection": connection, "e_pub": pub, "nonce_i": nonce_i,
                  "proof": proof, "ticket": ticket["ticket"], "generation": ticket["generation"],
                  "exp": ticket["exp"], "tnonce": ticket["nonce"]})
    shared = transport.shared_bytes(priv, hello["e_pub"])
    transcript = transport.transcript_of(relation, pub, nonce_i,
                                         hello["e_pub"], hello["nonce_r"])
    ask_key, reply_key = transport.session_keys(shared, transcript)
    expected = hmac.new(reply_key, ("resp|" + hello["session_id"]).encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, hello.get("mac", "")):
        raise UpstreamDenied(502, {"error": "transport handshake MAC mismatch"})
    _sessions[name] = {"ask_key": ask_key, "reply_key": reply_key,
                       "session_id": hello["session_id"],
                       "generation": ticket["generation"], "seq": 0, "rseq": 0}


def _get_ticket(connection):
    cached = _tickets.get(connection)
    if cached and cached["exp"] > int(time.time()) + TICKET_SPARE_S:
        return cached
    ticket = _tickets[connection] = call(AUTHD + "/ticket", {"connection": connection})
    return ticket
