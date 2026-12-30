"""核对短码的算法。控制面和被邀方的客户端各自算一遍，两边都用这一份公式，但用的是各自手里的数。

双方各出一个随机数。邀请方先把自己那个的承诺（哈希）写进邀请里，等对方出了数才亮出来：
谁都没法看着对方的数去凑一个相同的短码。中途有人换过任何一个数，两边算出的短码就不一样。
"""
import base64
import binascii
import hashlib
import json
import secrets

INVITE_FIELDS = ("token", "connection", "generation", "commitment", "expires_at")


def new_nonce():
    return secrets.token_hex(16)


def _digest(kind, *parts):
    return hashlib.sha256("|".join([kind, *map(str, parts)]).encode()).hexdigest()


def commitment_of(connection, generation, nonce):
    return _digest("commit", connection, generation, nonce)


def short_code(connection, generation, inviter_nonce, invitee_nonce):
    """六位数字，写成 123 456。试错次数由控制面限制，六位够用。"""
    number = int(_digest("sas", connection, generation, inviter_nonce, invitee_nonce), 16) % 1_000_000
    return f"{number // 1000:03d} {number % 1000:03d}"


def same_code(a, b):
    """人抄短码时空格、连字符随意；只比数字。空的永远不算对。"""
    digits_a, digits_b = ("".join(ch for ch in str(x) if ch in "0123456789") for x in (a, b))
    return bool(digits_a) and secrets.compare_digest(digits_a, digits_b)


def pack_invite(fields):
    """邀请是一整串字，交给对方就行。"""
    return base64.urlsafe_b64encode(json.dumps({k: fields[k] for k in INVITE_FIELDS}).encode()).decode()


def unpack_invite(text):
    try:
        fields = json.loads(base64.urlsafe_b64decode(str(text).strip().encode()))
        return {k: fields[k] for k in INVITE_FIELDS}
    except (binascii.Error, ValueError, KeyError, TypeError) as e:
        raise ValueError("invite unreadable") from e
