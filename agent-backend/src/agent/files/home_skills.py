"""家目录里的说明书型技能（skills/<名>/SKILL.md）：有哪些、各自一句话用途。

每次现读、不缓存：增删改说明书立刻生效。VM 里的脚本型技能不归这里（见 vmops.skills）。
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from integrations.r2 import home_client

PURPOSE_MAX = 120
READERS = 8   # 一份说明书在 R2 上读一次要几十毫秒，一起读
_MULTILINE_MARKS = ("", "|", ">", "|-", ">-")   # YAML 里这几种写法表示正文在后面缩进的几行


def manuals(skills_listing: str) -> list[tuple[str, str]]:
    """skills/ 目录的列表原文 → 有说明书的技能 [(名字, 说明书全文)]。
    文件服务出错时抛异常，不当成「没有技能」。"""
    try:
        entries = json.loads(skills_listing)["entries"]
    except Exception:
        if "not a directory" in skills_listing[:200]:
            return []   # 还没有 skills/ 这个文件夹
        raise RuntimeError(skills_listing[:200])
    names = [e.rstrip("/") for e in entries if e.endswith("/") and not e.startswith((".", "_"))]
    with ThreadPoolExecutor(READERS) as pool:
        texts = list(pool.map(lambda name: home_client.fetch("read", f"skills/{name}/SKILL.md"), names))
    out = []
    for name, text in zip(names, texts):
        if home_client.is_missing_file(text):
            continue   # 只有脚本、没有说明书的，不归这里管
        if not home_client.ok(text):
            raise RuntimeError(text[:200])
        out.append((name, text))
    return out


def scan(skills_listing: str) -> list[tuple[str, str]]:
    """同上，换成 [(名字, 一句话用途)]。"""
    return [(name, purpose(text)) for name, text in manuals(skills_listing)]


def no_machine(text: str) -> bool:
    """说明书的元数据里写了 machine: none：全程只读存储，不开机器。写了就由 quiet_turn 管住，不只是嘴上说。"""
    metadata, _ = _split_front_matter(text.lstrip("\ufeff").splitlines())
    return any(re.fullmatch(r"machine:\s*[\"']?none[\"']?", ln.strip(), re.I) for ln in metadata)


def menu() -> list[dict]:
    """输入框「/」菜单里不开机器的那一组：[{name, desc}]。只列名字能当命令打出来的。"""
    raw = home_client.fetch("list", "skills")
    return [{"name": name, "desc": purpose(text)} for name, text in manuals(raw)
            if re.fullmatch(r"[A-Za-z0-9_-]+", name) and no_machine(text)]


def purpose(text: str) -> str:
    """从说明书里取一句话用途。开头有 --- 元数据且写了 description 就用它；
    没有就用标题加正文第一段的头一句，所以现有的说明书不用改格式。"""
    metadata, body = _split_front_matter(text.lstrip("\ufeff").splitlines())
    return (_description(metadata) or _title_and_first_sentence(body) or "（说明书没写用途）")[:PURPOSE_MAX]


def _split_front_matter(lines: list[str]) -> tuple[list[str], list[str]]:
    """(开头两条 --- 之间的元数据, 其余正文)。"""
    if lines and lines[0].strip() == "---":
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), None)
        if end:
            return lines[1:end], lines[end + 1:]
    return [], lines


def _description(metadata: list[str]) -> str:
    """第一个有内容的 description；多行写法取后面缩进的几行。"""
    for i, ln in enumerate(metadata):
        if not ln.lower().startswith("description:"):
            continue
        value = ln.split(":", 1)[1].strip()
        if value in _MULTILINE_MARKS:
            value = _indented_block(metadata[i + 1:])
        value = value.strip("\"' ")
        if value:
            return value
    return ""


def _indented_block(lines: list[str]) -> str:
    block = []
    for ln in lines:
        if not ln.startswith((" ", "\t")):
            break
        block.append(ln.strip())
    return " ".join(block)


def _title_and_first_sentence(lines: list[str]) -> str:
    title, paragraph = "", []
    for ln in lines:
        s = ln.strip()
        if paragraph and (not s or s.startswith("#")):
            break   # 第一段到这里结束
        if s.startswith("#"):
            title = title or s.lstrip("#").strip()
        elif s:
            paragraph.append(s)
    first = re.split(r"(?<=[。！？；])", "".join(paragraph))[0]
    return "：".join(x for x in (title, first) if x)
