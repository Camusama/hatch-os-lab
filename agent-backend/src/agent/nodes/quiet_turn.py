"""用户点了一个「不唤醒机器」的技能（/名字，说明书里写了 machine: none）：这一轮只给模型读存储的工具。

菜单上写着不会唤醒，就得真的不会：能动机器的工具这一轮根本不交给模型；它硬要调，也在这里拦下，不会执行。
只管这一轮，用户说下一句话就恢复。
"""
import logging
import re

from langchain_core.messages import AIMessage, SystemMessage

from agent.files import home_skills
from integrations.r2 import home_client

_log = logging.getLogger(__name__)
READ_ONLY = {"list_home_skills", "load_skill", "list_files", "read_file", "search_memory", "fetch_url"}
_COMMAND = re.compile(r"\s*/([A-Za-z0-9_-]+)(?:\s|$)")


def _asked(messages: list) -> str:
    """用户最后一句话的文字。"""
    said = next((m.content for m in reversed(messages) if m.type == "human"), "")
    return said if isinstance(said, str) else "".join(b.get("text", "") for b in said if isinstance(b, dict))


def skill_of(messages: list) -> str:
    """这一轮用的是哪个不唤醒机器的技能；不是就是空串。"""
    found = _COMMAND.match(_asked(messages))
    if not found:
        return ""
    text = home_client.fetch("read", f"skills/{found[1]}/SKILL.md")
    if not home_client.ok(text):
        if not home_client.is_missing_file(text):
            _log.warning("说明书 %s 没读到，这一轮照常：%s", found[1], text[:100])
        return ""
    return found[1] if home_skills.no_machine(text) else ""


def note(skill: str) -> SystemMessage:
    return SystemMessage(content=(
        f"用户点的「/{skill}」是说明书型技能，不是脚本，全程不开机器。先用 load_skill(name='{skill}') 读说明书，再照着做；"
        "命令后面的字是用户的补充。这一轮只有读存储的工具，不能跑命令、不能改文件、不能派任务；"
        "说明书没让做的不要做，做不到的照实说。"))


def only_reading(tools: list) -> list:
    return [t for t in tools if t.name in READ_ONLY]


def hold(message: AIMessage) -> AIMessage:
    """模型凭记忆调了没给它的工具：不执行。就地改并返回原消息。"""
    kept = [c for c in message.tool_calls if c["name"] in READ_ONLY]
    if len(kept) < len(message.tool_calls):
        _log.warning("不唤醒机器的一轮里拦下：%s", [c["name"] for c in message.tool_calls if c not in kept])
        message.additional_kwargs.pop("tool_calls", None)
        message.tool_calls = kept
        if not kept and not message.content:
            message.content = "这个技能只读存储、不开机器，做到这里需要跑命令，所以停下了。"
    return message
