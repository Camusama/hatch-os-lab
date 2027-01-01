"""收件箱和聊天记录：两份 .log，一行一条。

平时放在家目录里，经文件服务的接口读写（家目录在 R2，不挂进来）。给了 LOG_DIR 就放在那个文件夹：
整套装在 Sprites 里时用，那边对 R2 只能读（deploy/sprites/compose.sprites.yml）。

整份读、整份写回，写的时候带上读到的那一版：中间被别人写过就重读再来，不会盖掉。
太长就把旧的改名收起来，另起一份；接口一次最多写 256 KB。
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("HOME_API_URL", "http://host.docker.internal:18083").rstrip("/")
TOKEN = os.environ.get("HOME_API_TOKEN", "")
LOG_DIR = os.environ.get("LOG_DIR", "")
KEEP_BYTES = 200_000
TRIES = 5


def _call(path, body=None):
    req = urllib.request.Request(URL + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Home-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _current(name):
    """(全文, 这一版的哈希)；还没有是 ("", None)。"""
    try:
        got = _call(f"/file?path={urllib.parse.quote(name)}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "", None
        raise
    if got["truncated"] or got["binary"]:
        raise ValueError(f"{name} 不是一份能续写的记录")
    return got["content"], got["sha256"]


def _on_disk(name):
    try:
        with open(os.path.join(LOG_DIR, name), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def read(name):
    text = _on_disk(name) if LOG_DIR else _current(name)[0]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def append(name, obj):
    line = json.dumps({"ts": time.time(), **obj}, ensure_ascii=False) + "\n"
    if LOG_DIR:
        with open(os.path.join(LOG_DIR, name), "a", encoding="utf-8") as f:
            f.write(line)
        return
    for left in reversed(range(TRIES)):
        text, version = _current(name)
        try:
            if len((text + line).encode()) > KEEP_BYTES:
                stem, ext = os.path.splitext(name)
                _call("/move", {"path": name, "to": f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}{ext}"})
                text, version = "", None
            _call("/write", {"path": name, "content": text + line, "expected_sha256": version, "must_be_new": version is None})
            return
        except urllib.error.HTTPError as e:
            if e.code != 409 or not left:
                raise
