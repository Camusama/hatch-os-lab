"""家目录里的说明书型技能（skills/<名>/SKILL.md）：有哪些、各自一句话用途。

每次现读、不缓存：增删改说明书立刻生效。VM 里的脚本型技能不归这里（见 vmops.skills）。
"""
import json
import re

from agent import home_client

PURPOSE_MAX = 120
_MULTILINE_MARKS = ("", "|", ">", "|-", ">-")   # YAML 里这几种写法表示正文在后面缩进的几行


def scan(skills_listing: str) -> list[tuple[str, str]]:
    """skills/ 目录的列表原文 → 有说明书的技能 [(名字, 一句话用途)]。
    文件服务出错时抛异常，不当成「没有技能」。"""
    try:
        entries = json.loads(skills_listing)["entries"]
    except Exception:
        if "not a directory" in skills_listing[:200]:
            return []   # 还没有 skills/ 这个文件夹
        raise RuntimeError(skills_listing[:200])
    out = []
    for e in entries:
        if not e.endswith("/") or e.startswith((".", "_")):
            continue
        name = e.rstrip("/")
        text = home_client.fetch("read", f"skills/{name}/SKILL.md")
        if home_client.is_missing_file(text):
            continue   # 只有脚本、没有说明书的，不归这里管
        if not home_client.ok(text):
            raise RuntimeError(text[:200])
        out.append((name, purpose(text)))
    return out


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
