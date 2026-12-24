"""教学版 AEAD 替代构造。不要用在真系统里。

Python 标准库没有 AEAD，所以这里用 HMAC-SHA256 拼一个，把结构讲清楚：
  HMAC 派生密钥流 XOR 明文 + HMAC 标签，encrypt-then-MAC。
真系统用 AES-256-GCM / XChaCha20-Poly1305，由成熟的密码库提供。

密封格式：base64( nonce[16] | 密文 | tag[32] )
"""
import base64
import hashlib
import hmac
import os


def _hmac(key, msg):
    return hmac.new(key, msg, hashlib.sha256).digest()


def _keystream_xor(key, nonce, data):
    out = bytearray()
    for i in range(0, len(data), 32):
        block = _hmac(key, nonce + (i // 32).to_bytes(8, "big"))
        out += bytes(a ^ b for a, b in zip(data[i:i + 32], block))
    return bytes(out)


def _tag(key, aad, nonce, ct):
    # AAD 带长度前缀，避免 AAD 和密文的边界被挪动
    return _hmac(key, len(aad).to_bytes(8, "big") + aad + nonce + ct)


def _subkeys(key, purpose):
    # 加密和认证用不同的子密钥；purpose 让“包 DEK”和“加密明文”互不通用
    return _hmac(key, b"enc:" + purpose), _hmac(key, b"mac:" + purpose)


def seal(key, purpose, aad, plaintext):
    enc_key, mac_key = _subkeys(key, purpose)
    nonce = os.urandom(16)
    ct = _keystream_xor(enc_key, nonce, plaintext)
    return base64.b64encode(nonce + ct + _tag(mac_key, aad, nonce, ct)).decode()


def unseal(key, purpose, aad, sealed):
    enc_key, mac_key = _subkeys(key, purpose)
    raw = base64.b64decode(sealed)
    nonce, ct, tag = raw[:16], raw[16:-32], raw[-32:]
    if not hmac.compare_digest(tag, _tag(mac_key, aad, nonce, ct)):  # 先验后解
        raise ValueError("authentication failed")
    return _keystream_xor(enc_key, nonce, ct)
