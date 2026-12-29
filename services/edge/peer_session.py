"""和 peer 的加密会话：握手一次，之后每次问答走密文帧。算法见 transport.py。"""
import hashlib
import hmac
import json
import time

import transport
from upstream import AUTHD, PEERS, UpstreamDenied, call, sign

TICKET_SPARE_S = 20   # 准入票剩余时间不到这么多就重新领

_sessions = {}  # peer 名 -> 已建立的会话 {"key", "session_id", "seq"（发）, "rseq"（收）}
_tickets = {}   # 连接名 -> 准入票缓存（到期前复用）


def ask(name, text):
    """问 peer 一句话，返回给调用方的整个对象。"""
    if name not in _sessions:
        _handshake(name)
    try:
        answer = _send_question(name, text)
    except (UpstreamDenied, ConnectionResetError) as e:
        if isinstance(e, UpstreamDenied) and e.code != 403:
            raise
        # peer 重启过（含休眠后被唤醒）、会话没了：重新握手再试一次。
        # peer 对不认识的会话是静默断连，不是回 403，所以两种都要认
        _handshake(name)
        answer = _send_question(name, text)
    session = _sessions[name]
    session["seq"] += 1
    plain = transport.aead_decrypt(session["key"], answer["frame"])
    if int(answer["frame"]["seq"]) != session["rseq"]:
        raise UpstreamDenied(502, {"error": "reply sequence mismatch"})
    session["rseq"] += 1
    return {f"{name}_reply": json.loads(plain)["reply"],
            "via": "peer-transport(encrypted) -> sentinel -> hostsvc"}


def _send_question(name, text):
    session = _sessions[name]
    frame = transport.aead_encrypt(session["key"], session["seq"],
                                   json.dumps({"text": text}).encode())
    return call(PEERS[name] + "/transport/msg",
                {"session_id": session["session_id"], "frame": frame})


def _handshake(name):
    """出示准入票和 authd 签的证明，换来会话密钥；对方回的 MAC 证明它也算出了同一把。"""
    connection = f"{name}-link"
    priv, pub = transport.new_ephemeral()
    nonce_i = transport.new_nonce()
    proof = sign(f"{connection}|{pub}|{nonce_i}", connection)
    ticket = _get_ticket(connection)
    hello = call(PEERS[name] + "/transport/hello",
                 {"connection": connection, "e_pub": pub, "nonce_i": nonce_i,
                  "proof": proof, "ticket": ticket["ticket"],
                  "exp": ticket["exp"], "tnonce": ticket["nonce"]})
    shared = transport.shared_bytes(priv, hello["e_pub"])
    transcript = transport.transcript_of(connection, pub, nonce_i,
                                         hello["e_pub"], hello["nonce_r"])
    key = transport.hkdf(shared, transcript.encode())
    expected = hmac.new(key, ("resp|" + hello["session_id"]).encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, hello.get("mac", "")):
        raise UpstreamDenied(502, {"error": "transport handshake MAC mismatch"})
    _sessions[name] = {"key": key, "session_id": hello["session_id"], "seq": 0, "rseq": 0}


def _get_ticket(connection):
    cached = _tickets.get(connection)
    if cached and cached["exp"] > int(time.time()) + TICKET_SPARE_S:
        return cached
    ticket = _tickets[connection] = call(AUTHD + "/ticket", {"connection": connection})
    return ticket
