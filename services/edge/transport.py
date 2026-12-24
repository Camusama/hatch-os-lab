"""Peer Transport 的教学版密码学（edge 与 peer 各持一份，内容相同）。

对照原图 Edge + Peer Transport：TLS + 混合 Noise（ML-KEM-768 + P-521）、
AES-GCM、证明绑定握手转录、未知 key ID 静默。

教学等价与已声明的简化：
- DH 用 RFC 3526 的 2048 位 MODP 群（有限域 DH）代替 X25519/ML-KEM 混合：
  stdlib 没有椭圆曲线与后量子 KEM；机制（临时密钥交换、转录哈希、
  HKDF 派生会话密钥）与原图一致，算法本身是教学级。
- AEAD 用安全盒同款教学构造（HMAC 密钥流 XOR + encrypt-then-MAC），
  不是 AES-GCM。
- “静默”在 HTTP 载体上的等价：不返回任何响应、直接关连接。
"""
import hashlib
import hmac
import os
import secrets

# RFC 3526 group 14（2048-bit MODP），g = 2
_P_HEX = (
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD1"
    "29024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245"
    "E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3D"
    "C2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D"
    "670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9"
    "DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AACAA68FFFFFFFFFFFFFFFF"
)
P = int(_P_HEX, 16)
G = 2


def new_ephemeral():
    priv = int.from_bytes(os.urandom(32), "big") % (P - 3) + 1
    return priv, pow(G, priv, P)


def shared_bytes(priv, other_pub):
    s = pow(other_pub, priv, P)
    return s.to_bytes((P.bit_length() + 7) // 8, "big")


def hkdf(secret, info, length=32):
    salt = hashlib.sha256(info).digest()
    prk = hmac.new(salt, secret, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def transcript_of(connection, e_init, nonce_i, e_resp, nonce_r):
    material = f"{connection}|{e_init}|{nonce_i}|{e_resp}|{nonce_r}".encode()
    return hashlib.sha256(material).hexdigest()


def aead_encrypt(key, seq, plaintext):
    nonce = seq.to_bytes(8, "big")
    stream, counter = b"", 0
    while len(stream) < len(plaintext):
        stream += hmac.new(key, b"enc" + nonce + counter.to_bytes(4, "big"),
                           hashlib.sha256).digest()
        counter += 1
    ct = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(key, b"tag" + nonce + ct, hashlib.sha256).hexdigest()
    return {"seq": seq, "ct": ct.hex(), "tag": tag}


def aead_decrypt(key, frame):
    seq = int(frame["seq"])
    nonce = seq.to_bytes(8, "big")
    ct = bytes.fromhex(frame["ct"])
    expected = hmac.new(key, b"tag" + nonce + ct, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(frame.get("tag", ""))):
        raise ValueError("tag mismatch")
    stream, counter = b"", 0
    while len(stream) < len(ct):
        stream += hmac.new(key, b"enc" + nonce + counter.to_bytes(4, "big"),
                           hashlib.sha256).digest()
        counter += 1
    return bytes(a ^ b for a, b in zip(ct, stream))


def new_nonce():
    return secrets.token_hex(8)
