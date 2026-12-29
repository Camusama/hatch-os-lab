"""只碰文件层、不需要 VM 的工具：家目录读写、说明书型技能、取网址。"""
import json
import logging
import os
import re
import time
import urllib.error

from langchain_core.tools import tool

from agent import fetch, home_client, runctx
from agent.tools import spec


_log = logging.getLogger(__name__)


def home_look(op: str, path: str) -> str:
    """助手读一个文件（read）或看一个目录（list），读到了就记一笔。
    派单时自动装载帮手设定（_load_custom_agent、_custom_agent_roster）不走这里：
    那是每次都发生的内部动作，记了会把真正的读写挤出最近 3 条。"""
    raw = home_client.fetch(op, path)
    if home_client.ok(raw):
        runctx.record_touch("fs", op, path)
    return raw


SKILL_PURPOSE_MAX = 120


def _skill_purpose(text: str) -> str:
    """从说明书里取一句话用途。开头有 --- 元数据且写了 description 就用它；
    没有就用标题加正文第一段的头一句，所以现有的说明书不用改格式。"""
    lines = text.lstrip("\ufeff").splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), None)
        if end:
            for i, ln in enumerate(lines[1:end], 1):
                if ln.lower().startswith("description:"):
                    d = ln.split(":", 1)[1].strip()
                    if d in ("", "|", ">", "|-", ">-"):   # 多行写法：取后面缩进的几行
                        more = []
                        for nxt in lines[i + 1:end]:
                            if not nxt.startswith((" ", "\t")):
                                break
                            more.append(nxt.strip())
                        d = " ".join(more)
                    d = d.strip("\"' ")
                    if d:
                        return d[:SKILL_PURPOSE_MAX]
            lines = lines[end + 1:]
    title, para = "", []
    for ln in lines:
        s = ln.strip()
        if s.startswith("#"):
            if para:
                break
            title = title or s.lstrip("#").strip()
        elif s:
            para.append(s)
        elif para:
            break
    first = re.split(r"(?<=[。！？；])", "".join(para))[0]
    return ("：".join(x for x in (title, first) if x) or "（说明书没写用途）")[:SKILL_PURPOSE_MAX]


def _home_skills() -> list[tuple[str, str]]:
    """扫家目录 skills/，返回有说明书（SKILL.md）的技能 [(名字, 一句话用途)]。
    每次现读、不缓存：增删改说明书立刻生效。文件服务出错时抛异常，不当成「没有技能」。"""
    raw = home_look("list", "skills")
    try:
        entries = json.loads(raw)["entries"]
    except Exception:
        if "not a directory" in raw[:200]:
            return []   # 还没有 skills/ 这个文件夹
        raise RuntimeError(raw[:200])
    out = []
    for e in entries:
        if not e.endswith("/") or e.startswith((".", "_")):
            continue
        name = e.rstrip("/")
        text = home_client.fetch("read", f"skills/{name}/SKILL.md")
        if text.startswith('{"error": "not a file"'):
            continue   # 只有脚本、没有说明书的，不归这里管
        if text.startswith(('{"error"', "家目录 API 出错")):
            raise RuntimeError(text[:200])
        out.append((name, _skill_purpose(text)))
    return out


@tool
@spec.declare("read")
def list_home_skills() -> str:
    """列出家目录里的说明书型技能：名字 + 一句话用途。走文件服务，不需要 VM，
    也不会叫醒它。用户要你做一件成品活时（写信、讲明白一个概念、排计划、拿主意、出简报），
    没提技能也先看这个；用户通常不知道准确名字，比如把 weather-brief 说成「天气简报」。按用途对上号，再用 load_skill 读说明书照着做。"""
    try:
        found = _home_skills()
    except Exception as e:
        return f"技能清单没有读到：文件服务出错（{e}）。这不等于没有技能，照实告诉用户暂时查不了。"
    if not found:
        return "家目录里还没有说明书型技能。"
    return "你的文件里现有的技能说明书：\n" + "\n".join(
        f"- {n}：{d}" for n, d in found)


@tool
@spec.declare("read")
def load_skill(name: str) -> str:
    """加载一个指令型技能：直接从家目录读 skills/<name>/SKILL.md 的内容，
    读到后按里面的说明行事。name 用 list_home_skills 清单里的准确名字。这条路走文件服务的只读 API，不经过用户的 VM，
    VM 关着也能加载。与 run_skill 的区别：那是把脚本送进 Sandbox 执行
    （执行型技能），这个只是把说明书读进上下文（指令型技能）。"""
    try:
        out = home_look("read", f"skills/{name}/SKILL.md")
    except Exception as e:
        return f"加载技能失败：{e}"
    if "not a file" in str(out)[:200]:
        # 家目录只存指令型技能（skills/<名>/SKILL.md）；weather 这类执行型技能是
        # 沙箱技能库里的 <名>.py，走 list_skills / run_skill，不在这里。
        return (f"家目录里没有指令型技能「{name}」（skills/{name}/SKILL.md 不存在）。\n"
                f"{list_home_skills.func()}\n"
                f"上面有对得上的，就用那个名字再读一次。都对不上、而它可能是执行型技能时，请先 list_skills 看技能库，再用 run_skill(name='{name}.py') 执行；"
                f"技能库里也没有的话，就是该技能不存在，如实告诉用户，不要编造结果。")
    return out


def _fetch_precheck(url: str) -> str | None:
    """名单外的直接拒，不拿去问主人。"""
    try:
        fetch.check_url(url)
    except fetch.FetchError as e:
        return f"没有取到：{e}"
    return None


@tool
@spec.declare("external", content=lambda url, **_: url, precheck=lambda url, **_: _fetch_precheck(url))
def fetch_url(url: str) -> str:
    """取一个 https 网址的内容（文本或 JSON），原样返回。由后端直接发请求，不需要 VM，也不会叫醒它。
    只能取允许名单里的网站（现在是 Open-Meteo 的天气和地名查询），只读，不能带账号或提交数据。
    返回第一行是「已取到」加时间，后面是对方返回的原文；答复里的数字只能照抄原文。
    返回「没有取到」就是失败：照实告诉用户，不许拿记忆里的或示例的数字顶替。"""
    host = fetch.check_url(url).hostname
    try:
        r = fetch.fetch(url)
    except fetch.FetchError as e:
        _log.warning("fetch_url pid=%s host=%s 没有取到：%s", os.getpid(), host, e)
        return f"没有取到：{e}"
    _log.warning("fetch_url pid=%s host=%s ip=%s status=%s bytes=%s ms=%s", os.getpid(), host,
                 r["ip"], r["status"], len(r["body"].encode()), r["ms"])
    return f"已取到（{time.strftime('%Y-%m-%d %H:%M:%S %z')}）\n{r['body']}"


@tool
@spec.declare("read")
def read_home_file(path: str) -> str:
    """直接读家目录里的一个文件（例如 memory/notes.md）。走文件服务的
    只读 API，不需要 VM 启动；只读，不能写。"""
    try:
        return home_look("read", path)
    except Exception as e:
        return f"读文件失败：{e}"


HOME_WRITE_WAIT_S = 10   # 文件服务每 3 秒写一次队列，正常几秒内就写进去


def _home_write_receipt(path: str, rid: str) -> str:
    """等文件服务把这次写入真正写进文件，按它登记的状态给回执。
    不转述它收件时那句「VM 在线后自动落盘」：那里的 VM 指常驻的 runtime-cell 心跳，
    和界面上会休眠的 VM（主沙箱）无关，模型照着转述就成了假话。"""
    t0 = time.monotonic()
    while True:
        try:
            rec = next((r for r in json.loads(home_client.fetch("staged"))["staged"]
                        if r["id"] == rid), None)
        except Exception:
            rec = None   # 状态暂时查不到，接着等
        st = (rec or {}).get("status", "pending")
        if st == "applied":
            runctx.record_touch("fs", "write", path)
            return f"已写好：{path} 已经写进文件，现在就读得到。这一步没有用到 VM，它睡着也不影响。"
        if st != "pending":
            return f"没有写成：{path} 这次写入被文件服务作废了（{st}），文件内容没有因此改变。"
        if time.monotonic() - t0 >= HOME_WRITE_WAIT_S:
            return (f"还没写好：文件服务收下了 {path}，但等了 {HOME_WRITE_WAIT_S} 秒还没写进文件。"
                    "这是文件服务自己的排队，和 VM 是否休眠无关。"
                    "照实告诉用户还没写好，稍后用 read_home_file 核对。")
        time.sleep(0.4)


@tool
@spec.declare("write", content=lambda path, content, **_: f"写文件 {path}\n{content}")
def write_home_file(path: str, content: str) -> str:
    """往家目录写一个文本文件（整份覆盖，要追加就先读出原文再连同新内容一起写）。
    走文件服务，不需要 VM，也不会叫醒它。本工具等文件真正写进去才返回：
    说「已写好」就是写好了，不用再读一遍核对；没写成或还没写进去也会明说。"""
    try:
        rid = home_client.write(path, content)
    except urllib.error.HTTPError as e:
        return f"没有写成：文件服务拒绝了（{e.read().decode('utf-8', 'replace')[:200]}）"
    except Exception as e:
        return f"没有写成：{e}"
    return _home_write_receipt(path, rid)
