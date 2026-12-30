"""离线检查：同伴通道的问与答是否共用密钥和 nonce。不连任何服务。
用法：agent-backend/.venv/bin/python tools/evidence/muse-community-20261229/nonce-check.py services/edge
问、答的起始序号都是 0，见 services/edge/peer_session.py 的 _handshake 和 services/peer/app.py 的 _transport_hello。
"""
import secrets
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import transport  # noqa: E402

key = secrets.token_bytes(32)
question, reply = b'{"text": "0123456789abcdef"}', b'{"reply": "fedcba987654321"}'
a = bytes.fromhex(transport.aead_encrypt(key, 0, question)["ct"])
b = bytes.fromhex(transport.aead_encrypt(key, 0, reply)["ct"])


def xor(x, y):
    return bytes(i ^ j for i, j in zip(x, y))


n = min(len(question), len(reply))
print("两个方向的第 0 帧用了同一段密钥流：", xor(a[:n], b[:n]) == xor(question, reply))
