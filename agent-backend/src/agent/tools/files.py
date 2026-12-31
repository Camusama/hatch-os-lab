"""看和改文件的工具。只找常开的存储服务，不需要沙箱，也不会叫醒它。

凭路径分：/workspace/… 和 /skills/… 是这条对话那台机器的（HatchOS VM 或 E2B，由 pin 定死），其余是用户的家目录（相对路径，如 memory/notes.md）。
改动都不会盖掉没看过的内容：整份重写要带上读到的那一版，局部改动由原文定位。
"""
from typing import Annotated

from langchain_core.tools import InjectedToolArg, tool

from agent.common import runctx
from agent.compute import computes
from agent.storage import file_points, files_client
from agent.storage.files_client import Conflict, FilesError
from agent.tools import spec

Area = Annotated[str, InjectedToolArg]   # /workspace 在哪一处由 pin 定死，不给模型填
ON_MACHINE = ("workspace", "skills")
_AT = {"microvm": {"workspace": "", "skills": ".hatch-skills"}}   # 那一处的根就是 /workspace；没写的两处按原名放
VIEW_MAX = 7000        # 一次给模型看多少字；比工具结果的上限小，免得中间被截掉还以为看全了
SEEN_CHARS = 12
CHANGED = "这个文件在你读过之后又被改过"


def _place(path: str, machine: str) -> tuple[str, str]:
    """→ (哪一处, 那处里的路径)。machine 是这条对话那台机器的文件所在的那一处。"""
    p = path.strip()
    if not p.startswith("/"):
        return "home", p
    top, _, rest = p.strip("/").partition("/")
    if top not in ON_MACHINE:
        raise FilesError(400, "以 / 开头的路径只认沙箱里的 /workspace 和 /skills；家目录的文件不要写开头的 /")
    return machine, "/".join(x for x in (_AT.get(machine, {}).get(top, top), rest) if x)


def _own_machine(path: str = "", **_) -> dict | str:
    """/workspace 指这条对话自己那台机器的才行：别处也有同名文件夹，不能改错地方。"""
    return computes.pin_files() if path.strip().startswith("/") else {}


def _named(path: str, area: str) -> str:
    """送审时写明是哪一端的：两端都有 /workspace，在一端批过的不能拿到另一端用。"""
    return f"{path}（{computes.LABEL['microvm']}）" if area == "microvm" and path.strip().startswith("/") else path


@tool
@spec.declare("read", pin=_own_machine)
def list_files(path: str = "", area: Area = "sandbox") -> str:
    """看一个文件夹里有什么。path 留空是用户的家目录（memory/、notes/、skills/ 等）；
    /workspace 或 /skills 开头是这条对话那台机器里的（HatchOS VM 和 E2B 可以，别的端用 sandbox_exec）。不需要机器醒着，也不会叫醒它。"""
    try:
        area, rel = _place(path, area)
        items = files_client.AREAS[area].list_dir(rel)["items"]
    except FilesError as e:
        return f"没有看成：{e}"
    runctx.record_touch("fs", "list", path.strip() or "家目录")
    if not items:
        return "这个文件夹是空的。"
    return "\n".join(i["name"] + "/" if i["type"] == "dir" else f"{i['name']}（{i['size']} 字节）" for i in items)


def _window(text: str, start_line: int) -> tuple[str, int, int, int]:
    """从 start_line 起，放得下的整行。→ (内容, 起, 止, 总行数)。一行就超长的，截到上限。"""
    lines = text.splitlines(keepends=True)
    first = max(1, start_line)
    out, last = "", first - 1
    for line in lines[first - 1:]:
        if out and len(out) + len(line) > VIEW_MAX:
            break
        out += line[:VIEW_MAX]
        last += 1
    return out, first, last, len(lines)


@tool
@spec.declare("read", pin=_own_machine)
def read_file(path: str, start_line: int = 1, area: Area = "sandbox") -> str:
    """读一个文本文件，如 memory/notes.md（家目录）或 /workspace/a.py（这条对话的 HatchOS VM 或 E2B）。不需要沙箱醒着，也不会叫醒它。
    第一行方括号里是说明，不是文件内容；里面的「版本」在用 write_file 整份重写时要填进 seen。
    文件长就只给一段，接着看传 start_line。"""
    try:
        area, rel = _place(path, area)
        f = files_client.AREAS[area].read(rel)
    except FilesError as e:
        return f"没有读到：{e}"
    runctx.record_touch("fs", "read", path.strip())
    if f["binary"]:
        return f"这不是文本文件（{f['size']} 字节），读不了内容。"
    body, first, last, total = _window(f["content"], start_line)
    if len(body) == len(f["content"]) and not f["truncated"]:
        return f"[版本 {f['sha256'][:SEEN_CHARS]}]\n{body}"
    more = "更多行" if f["truncated"] else f"{total} 行"
    return f"[只是第 {first}–{last} 行，文件共 {more}；没看全，不能整份重写，要改用 edit_file]\n{body}"


def _current(area: str, rel: str, seen: str) -> str:
    """现在这一版的完整编号；和读到的那一版对不上就抛 Conflict。"""
    sha = files_client.AREAS[area].read(rel)["sha256"] or ""
    if len(seen) < SEEN_CHARS or not sha.startswith(seen):
        raise Conflict(409, "changed since you read it")
    return sha


def _written(path: str, pending: bool) -> str:
    where = path.strip()
    if pending:
        return (f"还没写好：文件服务收下了 {where}，但存文件的盘暂时没挂上，挂上就写进去。"
                "这和沙箱是否休眠无关。照实告诉用户还没写好，稍后用 read_file 核对。")
    runctx.record_touch("fs", "write", where)
    return f"已写好：{where} 已经写进文件，现在就读得到。这一步没有用到沙箱。"


@tool
@spec.declare("write", content=lambda path, content, area, **_: f"写文件 {_named(path, area)}\n{content}", pin=_own_machine)
def write_file(path: str, content: str, seen: str = "", area: Area = "sandbox") -> str:
    """写一个文本文件（整份）。新文件直接写，缺的文件夹会自动建好；已经有的文件要先用 read_file 读过，把它给的版本填进 seen，
    中间被别人改过就不会写，免得盖掉。只改一小处或在末尾加几行，用 edit_file 更稳。
    path 同 read_file。不需要沙箱醒着；说「已写好」就是写好了，不用再读一遍核对。"""
    seen = seen.strip()
    try:
        area, rel = _place(path, area)
        expected = _current(area, rel, seen) if seen else None
        file_points.before_change(area)
        r = files_client.AREAS[area].write(rel, content, expected=expected, new=not seen)
    except Conflict:
        why = CHANGED if seen else "已经有这个文件"
        return f"没有写成：{why}，内容没有动。先用 read_file 看现在的内容，把要改的合进去，再带上新的 seen 写。"
    except FilesError as e:
        return f"没有写成：{e}"
    return _written(path, r["pending"])


@tool
@spec.declare("write", content=lambda path, old, new, area, **_: f"改文件 {_named(path, area)}\n把：\n{old}\n改成：\n{new}", pin=_own_machine)
def edit_file(path: str, old: str, new: str, area: Area = "sandbox") -> str:
    """改文件里的一处：把 old 这段原文换成 new，其余不动。old 要和文件里一字不差，并且只出现一次，不够独特就多带几行。
    old 留空是在文件末尾加上 new。path 同 read_file。不需要沙箱醒着。"""
    try:
        area, rel = _place(path, area)
        f = files_client.AREAS[area].read(rel)
        if f["binary"] or f["truncated"]:
            return "没有改：这个文件太大或不是文本，这里改不了。沙箱里的可以用 sandbox_exec 改。"
        text, found = f["content"], f["content"].count(old) if old else 1
        if found != 1:
            return f"没有改：要换的那段原文在文件里{'找不到' if not found else f'有 {found} 处'}，内容没有动。先用 read_file 看准再改。"
        gap = "" if old or not text or text.endswith("\n") else "\n"
        file_points.before_change(area)
        r = files_client.AREAS[area].write(rel, text.replace(old, new, 1) if old else text + gap + new, expected=f["sha256"])
    except Conflict:
        return "没有改：刚好有别人在改这个文件，内容没有被盖掉。重新读一遍再改。"
    except FilesError as e:
        return f"没有改：{e}"
    return _written(path, r["pending"])


@tool
@spec.declare("write", content=lambda path, whole_folder, area, **_: f"删除{'整个文件夹' if whole_folder else '文件'} {_named(path, area)}", pin=_own_machine)
def delete_file(path: str, whole_folder: bool = False, area: Area = "sandbox") -> str:
    """删一个文件；whole_folder=true 时连里面的东西一起删掉整个文件夹。只删用户明确要删的。
    path 同 read_file。不需要沙箱醒着。删之前的样子记在「文件和技能」的历史版本里，用户能找回来（单个超过 16 MB 的和缓存除外）。"""
    try:
        area, rel = _place(path, area)
        file_points.before_change(area)
        files_client.AREAS[area].delete(rel, recursive=whole_folder)
    except FilesError as e:
        return f"没有删：{e}"
    runctx.record_touch("fs", "delete", path.strip())
    return f"已删除：{path.strip()}。用户想找回来，可以去设置里的「文件和技能 → 历史版本」。"
