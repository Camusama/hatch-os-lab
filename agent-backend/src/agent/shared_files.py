"""家目录里唯一给云端看的文件夹：家目录 workspace/ ⇄ 云端机器的共享文件夹。

状态留在文件层，机器只是用的时候拿一份：命令前把家目录的拿过去（bring），命令后把改过的交回来（hand_back）。
家目录的其余部分（备忘、技能、收件箱）不出这台 Mac。
- 只搬文本，每个最大 256KB（文件服务的写入上限），最多 50 个；搬不了的在结果里说明。
- 两边都改过：交回来时带着拿走那一刻的哈希，对不上文件服务就记冲突，不覆盖。
- 文件服务没有删除接口：云端删掉的文件，家目录里还在，下次又会出现。
"""
import hashlib
import json
import re
import urllib.error
import urllib.parse
from typing import NamedTuple

from agent import home_client

HOME_DIR = "workspace"
MAX_BYTES = 256 * 1024
MAX_FILES = 50
_MAX_DIRS = 50
# 在机器里跑：列出普通文件（不跟链接）的大小和哈希，太大的不算哈希
_SCAN = """import hashlib, json, os, sys
root, top, most = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
rows = []
for d, dirs, names in os.walk(root):
    dirs.sort()
    for n in sorted(names):
        p = os.path.join(d, n)
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        big = os.path.getsize(p) > top or len(rows) >= most
        rows.append([os.path.relpath(p, root), None if big else hashlib.sha256(open(p, "rb").read()).hexdigest()])
        if len(rows) > most + 20:
            break
print(json.dumps(rows))"""


class Home(NamedTuple):
    files: dict[str, bytes]   # 相对路径 → 内容
    waiting: set[str]         # 已交给文件服务、还没落盘的：这时家目录里看到的还是旧的
    skipped: list[str]        # 搬不了的


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe(rel: str) -> bool:
    """机器那边报来的路径不可信：只认普通的相对路径。"""
    parts = rel.split("/")
    return bool(rel) and len(rel) <= 300 and not re.search(r"[\x00-\x1f\\]", rel) and \
        all(p and p not in (".", "..") and not p.startswith(".git") for p in parts)


def _get(op: str, path: str) -> str:
    return home_client.request(f"/{op}?path={urllib.parse.quote(path)}", timeout=5)


def _waiting() -> set[str]:
    rows = json.loads(home_client.request("/staged", timeout=5)).get("staged", [])
    return {r["path"].removeprefix(HOME_DIR + "/") for r in rows
            if r.get("status") == "pending" and str(r.get("path", "")).startswith(HOME_DIR + "/")}


def _read_home() -> tuple[dict[str, bytes], list[str]]:
    """({相对路径: 内容}, 搬不了的)。文件夹还没有就是空的；文件服务出错则抛，不当成空的。"""
    files, skipped, todo, seen = {}, [], [""], 0
    while todo:
        folder = todo.pop()
        seen += 1
        if seen > _MAX_DIRS:
            skipped.append(f"{folder}（文件夹太多）")
            break
        try:
            entries = json.loads(_get("list", f"{HOME_DIR}/{folder}".rstrip("/")))["entries"]
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and not folder:
                return {}, []
            raise
        for name in entries:
            rel = f"{folder}{name}"
            if name.endswith("/"):
                todo.append(rel)
            elif not safe(rel) or len(files) >= MAX_FILES:
                skipped.append(rel)
            else:
                text = _get("read", f"{HOME_DIR}/{rel}")
                data = text.encode()
                if "\ufffd" in text or len(data) > MAX_BYTES:   # 不是文本，或太大写不回来
                    skipped.append(rel)
                else:
                    files[rel] = data
    return files, skipped


def _write_home(rel: str, data: bytes, expected: str | None) -> bool:
    """交回一个文件。expected 是拿走那一刻的哈希。搬不了返回 False。"""
    if not safe(rel) or len(data) > MAX_BYTES:
        return False
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return False
    home_client.write(f"{HOME_DIR}/{rel}", text, expected)
    return True


def snapshot() -> Home:
    waiting = _waiting()   # 先看排队的再读文件：反过来会把刚落盘的当成旧内容
    files, skipped = _read_home()
    return Home(files, waiting, skipped)


def _scan(machine, name: str, folder: str) -> tuple[dict[str, str], list[str]]:
    """机器那边的 ({路径: 哈希}, 搬不了的)。"""
    rows = json.loads(machine.must(name, ["python3", "-c", _SCAN, folder, str(MAX_BYTES), str(MAX_FILES)]))
    return ({p: h for p, h in rows if h and safe(p)}, [p for p, h in rows if not h or not safe(p)])


def bring(machine, name: str, folder: str, home: Home) -> dict[str, str]:
    """命令之前：家目录有新的就拿过去，返回机器上现在的哈希。以家目录为准，被盖掉的那份改名留着（<folder>-old/）。"""
    if not home.files:
        return {}
    have, _ = _scan(machine, name, folder)
    fresh = {rel: data for rel, data in home.files.items() if rel not in home.waiting and have.get(rel) != sha(data)}
    for rel, data in fresh.items():
        if rel in have:
            machine.put(name, f"{folder}-old/{rel}", machine.read(name, f"{folder}/{rel}"))
        machine.put(name, f"{folder}/{rel}", data)
        have[rel] = sha(data)
    if fresh:   # 文件接口写出来的归 root，命令要改得动
        machine.must(name, ["chown", "-R", "-h", machine.USER, folder], user="root")
    return have


def hand_back(machine, name: str, folder: str, home: Home, before: dict[str, str] | None = None) -> list[str]:
    """命令之后：和家目录不一样的交回去，返回交不回去的。"""
    after, left = _scan(machine, name, folder)
    for rel, digest in after.items():
        was = sha(home.files[rel]) if rel in home.files else None
        if digest == was or (rel in home.waiting and (before or {}).get(rel) == digest):
            continue   # 没变，或上一次交的还在排队
        data = machine.read(name, f"{folder}/{rel}")
        # 读的时候又被后台程序改了：不交半个文件，下一条命令再交
        if sha(data) != digest or not _write_home(rel, data, was):
            left.append(rel)
    return left
