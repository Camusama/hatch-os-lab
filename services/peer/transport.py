"""Peer Transport（生产级原语版，2026-12-25 升级）。

握手与原图同构：临时密钥交换 → 转录哈希绑定连接名与代次/双方临时公钥/
双方 nonce → HKDF 按方向派生两把会话密钥 → 逐帧 AEAD + 序号防重放；准入票
与 authd 的 HMAC 成绩单证明在 app 层校验（不在本模块）。

算法（全部是标准生产原语，经 cryptography 库）：
- 密钥交换：X25519（临时密钥，公钥以 base64 进线协议）
- KDF：HKDF-SHA256（盐取转录哈希摘要，与旧版一致）
- AEAD：AES-256-GCM，nonce = 序号的 96-bit 大端编码，序号同时作 AAD 绑定。
  同一把密钥下序号不能重复，靠三条一起保证：问和答各用一把密钥、各计各的序号
  （两边都从 0 数，共用一把就会撞）；取序号到发出去这一段由调用方加锁；
  发送失败就丢掉整个会话重新握手，不拿旧序号再发

仍声明的教学简化：
- 未做 ML-KEM-768 后量子混合（本容器的 cryptography 不含 ML-KEM；
  混合构造的 X25519 一半已是生产形态，PQ 一半待有库时补入握手）
- “静默”在 HTTP 载体上的等价：不返回任何响应、直接关连接。
"""
import base64
import hashlib
import hmac
import secrets

from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def new_ephemeral():
    priv = X25519PrivateKey.generate()
    pub = base64.b64encode(
        priv.public_key().public_bytes_raw()).decode()
    return priv, pub


def shared_bytes(priv, other_pub_b64):
    other = X25519PublicKey.from_public_bytes(
        base64.b64decode(other_pub_b64))
    return priv.exchange(other)


def hkdf(secret, info, length=32):
    salt = hashlib.sha256(info).digest()
    prk = hmac.new(salt, secret, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def session_keys(shared, transcript):
    """一次握手派生两把密钥：(提问方 → 回答方, 回答方 → 提问方)。"""
    return (hkdf(shared, f"{transcript}|i2r".encode()),
            hkdf(shared, f"{transcript}|r2i".encode()))


def relation_of(connection, generation):
    """握手绑定的是「哪条连接的第几代」，不只是连接名：换了代，上一代的证明和转录都对不上。"""
    return f"{connection}#{generation}"


def transcript_of(relation, e_init, nonce_i, e_resp, nonce_r):
    material = f"{relation}|{e_init}|{nonce_i}|{e_resp}|{nonce_r}".encode()
    return hashlib.sha256(material).hexdigest()


def aead_encrypt(key, seq, plaintext):
    nonce = seq.to_bytes(12, "big")
    ct = AESGCM(key).encrypt(nonce, plaintext, seq.to_bytes(8, "big"))
    return {"seq": seq, "ct": ct.hex()}


def aead_decrypt(key, frame):
    seq = int(frame["seq"])
    nonce = seq.to_bytes(12, "big")
    ct = bytes.fromhex(frame["ct"])
    return AESGCM(key).decrypt(nonce, ct, seq.to_bytes(8, "big"))


def new_nonce():
    return secrets.token_hex(8)
