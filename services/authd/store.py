"""安全盒的落盘部分：条目库（kek + entries.json）和哈希链审计。

调用方负责加锁。本模块不打印、不在异常里带任何秘密内容。
"""
import hashlib
import json
import os
import re
import time
import uuid

from crypto import seal, unseal

PUBLIC_FIELDS = ("id", "kind", "label", "username_hint", "bound_origin", "status", "created_at")
PEER_LINK = "peer-link"
# 只认小写 ASCII 的 https origin（国际化域名须写成 punycode），不许带路径、账号或通配
ORIGIN = re.compile(r"https://[a-z0-9-]+(\.[a-z0-9-]+)+(:[0-9]{1,5})?")


def write_atomic(path, data):
    """先写临时文件再原子替换：断电后要么是旧的要么是新的，不会是半截。"""
    tmp = path + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def mask_username(name):
    """someone8@example.com -> s***e8@e***.com：只够认出是哪个账号。"""
    local, at, domain = name.rpartition("@")
    if not at:
        local, domain = name, ""
    masked = local[0] + "***" + local[-2:] if len(local) >= 6 else local[:1] + "***"
    if domain:
        host, dot, tld = domain.rpartition(".")
        masked += "@" + (host[:1] + "***" + dot + tld if dot else "***")
    return masked


class Vault:
    def __init__(self, root):
        os.makedirs(root, exist_ok=True)
        kek_path = os.path.join(root, "kek")
        self.path = os.path.join(root, "entries.json")
        legacy_path = os.path.join(root, "peer.key")  # v1 的单个密钥文件

        if not os.path.exists(kek_path):
            if os.path.exists(self.path):
                # KEK 丢了 = 全部条目作废。绝不悄悄换一把新的把事故盖住
                raise SystemExit("kek missing but entries.json exists; refusing to start")
            write_atomic(kek_path, os.urandom(32))
        self.kek = read_bytes(kek_path)

        self.entries = json.loads(read_bytes(self.path)) if os.path.exists(self.path) else []
        self.created_peer_link = not any(e["label"] == PEER_LINK and e["kind"] == "connection_secret"
                                         for e in self.entries)
        legacy = read_bytes(legacy_path) if os.path.exists(legacy_path) else None
        if self.created_peer_link:
            # 从 v1 升级时沿用旧密钥，指纹不变，旧证明仍验得过
            self._add("connection_secret", PEER_LINK, "", "", legacy or os.urandom(32))
        if not any(e["label"] == "alice-link" and e["kind"] == "connection_secret"
                   for e in self.entries):
            # 第二条连接（alice 的 peer cell）有自己独立的一把钥匙
            self._add("connection_secret", "alice-link", "", "", os.urandom(32))
        if legacy is not None:
            # 确认条目里解得出同一把钥匙，才删掉 v1 留下的明文文件
            if self.open_secret(self.peer_link()) == legacy:
                os.remove(legacy_path)
            else:
                print("warning: legacy peer.key differs from peer-link entry, left in place", flush=True)

    @staticmethod
    def _aad(entry):
        # 绑 id + bound_origin：密文搬到别的条目或站点下就解不开
        return json.dumps([entry["id"], entry["bound_origin"]]).encode()

    def _save(self, entries):
        write_atomic(self.path, json.dumps(entries, ensure_ascii=False, indent=2).encode())
        self.entries = entries

    def _seal_into(self, entry, secret):
        """给条目换一把新 DEK 并重新密封；AAD 取条目当前的 id + bound_origin。"""
        dek = os.urandom(32)  # 一条一钥
        entry["secret_blob"] = seal(dek, b"secret", self._aad(entry), secret)
        entry["dek_wrapped"] = seal(self.kek, b"dek-wrap", self._aad(entry), dek)

    def _add(self, kind, label, username_hint, bound_origin, secret):
        entry = {"id": str(uuid.uuid4()), "kind": kind, "label": label,
                 "username_hint": username_hint, "bound_origin": bound_origin,
                 "status": "active",
                 "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self._seal_into(entry, secret)
        self._save(self.entries + [entry])
        return entry

    def add_password(self, label, username, password, bound_origin):
        if not ORIGIN.fullmatch(bound_origin):
            raise ValueError("bound_origin must be an exact https origin")
        secret = json.dumps({"username": username, "password": password}).encode()
        return self._add("password", label, mask_username(username), bound_origin, secret)

    def update_password(self, entry, label=None, bound_origin=None, username=None, password=None):
        """改一条登录，None = 不变。站点绑在 AAD 里，所以改站点也要在盒内解开再重新密封；
        明文只在这个函数的局部变量里，不返回。DEK 一并轮换。"""
        if bound_origin is not None and not ORIGIN.fullmatch(bound_origin):
            raise ValueError("bound_origin must be an exact https origin")
        new = dict(entry)
        if label is not None:
            new["label"] = label
        if bound_origin is not None or username is not None or password is not None:
            login = json.loads(self.open_secret(entry))
            if username is not None:
                login["username"] = username
                new["username_hint"] = mask_username(username)
            if password is not None:
                login["password"] = password
            if bound_origin is not None:
                new["bound_origin"] = bound_origin
            self._seal_into(new, json.dumps(login).encode())
        self._save([new if e["id"] == entry["id"] else e for e in self.entries])
        return new

    def delete(self, entry):
        """整条移除，密文和包好的 DEK 一起消失。"""
        self._save([e for e in self.entries if e["id"] != entry["id"]])

    def open_secret(self, entry):
        """盒内解密。返回值是明文，只许短暂停留在调用方的局部变量里。"""
        dek = unseal(self.kek, b"dek-wrap", self._aad(entry), entry["dek_wrapped"])
        return unseal(dek, b"secret", self._aad(entry), entry["secret_blob"])

    def get(self, entry_id):
        return next((e for e in self.entries if e["id"] == entry_id), None)

    def peer_link(self):
        return next(e for e in self.entries
                    if e["label"] == PEER_LINK and e["kind"] == "connection_secret")

    def connection(self, name):
        """按连接名取 connection_secret 条目。bob-link 是 peer-link 的别名
        （同一把钥匙：v1 只有一个 peer 时它就叫 peer-link）；
        alice-link 是独立条目、独立钥匙。找不到返回 None。"""
        if name in (PEER_LINK, "bob-link"):
            return self.peer_link()
        return next((e for e in self.entries
                     if e["label"] == name and e["kind"] == "connection_secret"), None)

    def put(self, entry):
        """用改过的条目换掉同编号的那条；库里没有就是新增。"""
        rest = [e for e in self.entries if e["id"] != entry["id"]]
        self._save(rest + [entry] if len(rest) == len(self.entries)
                   else [entry if e["id"] == entry["id"] else e for e in self.entries])

    def set_status(self, entry, status):
        self.put({**entry, "status": status})

    def next_connection(self, name, generation):
        """这条连接新一代的条目：换一把新钥匙，上一代签过的东西全部验不过。只算不存。"""
        old = self.connection(name)
        entry = dict(old) if old else {
            "id": str(uuid.uuid4()), "kind": "connection_secret", "label": name,
            "username_hint": "", "bound_origin": "",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        entry.update(status="active", generation=generation)
        self._seal_into(entry, os.urandom(32))
        return entry

    def public_list(self):
        # 按白名单挑字段：以后加了新的密文字段，也不会被顺手带出去
        return [{k: e[k] for k in PUBLIC_FIELDS} for e in self.entries]


def generation_of(entry):
    """连接是第几代。有代次之前建的条目都是第 1 代。"""
    return entry.get("generation", 1)


class AuditLog:
    """每行 = 事件 + prev_hash + 本行哈希。改动、删除、插入中间任一行，链就断。

    局限：没有外部锚点。能改写整个文件的人可以截掉末尾，或从头重算整条链。
    """

    GENESIS = "0" * 64

    def __init__(self, path):
        self.path = path
        records = self.read()["audit"]
        self.last_hash = records[-1]["hash"] if records else self.GENESIS

    @staticmethod
    def _digest(record):
        body = {k: v for k, v in record.items() if k != "hash"}
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    def append(self, event, entry, reason=None):
        # 关于条目，只记 id 和标签；不记 origin、账号、令牌
        record = {"ts": time.time(), "event": event,
                  "entry_id": entry["id"] if entry else None,
                  "label": entry["label"] if entry else None}
        if reason:
            record["reason"] = reason
        record["prev_hash"] = self.last_hash
        record["hash"] = self._digest(record)
        with open(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.last_hash = record["hash"]
        return record["hash"]  # 回执：调用方拿这串哈希能在审计账里定位这一条

    def read(self):
        records, chain_ok, prev = [], True, self.GENESIS
        if os.path.exists(self.path):
            with open(self.path) as f:
                for line in f:
                    try:
                        record = json.loads(line)
                        ok = record["prev_hash"] == prev and record["hash"] == self._digest(record)
                    except (ValueError, KeyError, TypeError):
                        chain_ok = False
                        continue
                    chain_ok = chain_ok and ok
                    prev = record["hash"]
                    records.append(record)
        return {"chain_ok": chain_ok, "audit": records}
