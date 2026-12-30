"""备忘 2.3 的 nonce-check 照原方法复验：问与答的第 0 帧还是不是同一段密钥流。不连任何服务。
用法：agent-backend/.venv/bin/python tools/evidence/community-fixes-20261229/nonce-check.py services/edge
修前脚本与输出在 tools/evidence/muse-community-20261229/nonce-check.*。
"""
import secrets
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import transport  # noqa: E402

question, reply = b'{"text": "0123456789abcdef"}', b'{"reply": "fedcba987654321"}'


def xor(x, y):
    return bytes(i ^ j for i, j in zip(x, y))


def same_keystream(ask_key, reply_key, seq=0):
    n = min(len(question), len(reply))
    a = bytes.fromhex(transport.aead_encrypt(ask_key, seq, question)["ct"])
    b = bytes.fromhex(transport.aead_encrypt(reply_key, seq, reply)["ct"])
    return xor(a[:n], b[:n]) == xor(question, reply)


one = secrets.token_bytes(32)
print("对照，共用一把密钥（修前的做法），第 0 帧同一段密钥流：", same_keystream(one, one))
mine, their = transport.new_ephemeral(), transport.new_ephemeral()
transcript = transport.transcript_of("bob-link", mine[1], "ni", their[1], "nr")
edge_keys = transport.session_keys(transport.shared_bytes(mine[0], their[1]), transcript)
peer_keys = transport.session_keys(transport.shared_bytes(their[0], mine[1]), transcript)
print("真握手一次，两端各自算出的两把密钥一致：", edge_keys == peer_keys)
print("两个方向的密钥不同：", edge_keys[0] != edge_keys[1])
print("修后，前 1000 个序号里跨方向撞上的：", sum(same_keystream(*edge_keys, seq) for seq in range(1000)))
