"""Custom Agent：家目录里 agents/<name>/AGENT.md 定义的人格 + 指令，派出时注入子对话。"""
import json

from integrations.r2 import home_client

MEMORY_MAX_CHARS = 1500   # 长期记忆只带开头这么多进子对话


def load(name: str) -> tuple[str, str] | None:
    """返回 (一句话用途, 人格与指令)；没有这个 agent 返回 None。"""
    raw = home_client.fetch("read", f"agents/{name}/AGENT.md")
    if not home_client.ok(raw):
        return None
    description, prompt_lines, in_prompt = "", [], False
    for line in raw.splitlines():
        if line.strip() == "---":   # 分隔线以上是说明，以下是指令
            in_prompt = True
        elif in_prompt:
            prompt_lines.append(line)
        elif line.lower().startswith("description:"):
            description = line.split(":", 1)[1].strip()
    persona = f"【自定义 agent 身份】你现在是自定义 agent「{name}」。\n" + "\n".join(prompt_lines).strip()
    memory = home_client.fetch("read", f"agents/{name}/memory/notes.md")
    if memory and home_client.ok(memory):
        persona += f"\n\n【你的长期记忆（家目录 agents/{name}/memory/notes.md）】\n" + memory[:MEMORY_MAX_CHARS]
    return description, persona


def describe_all(agents_listing: str) -> list[tuple[str, str | None]]:
    """agents/ 目录的列表原文 → [(名字, 一句话用途)]；AGENT.md 读不到的用途是 None。
    列表读不出来就当一个都没有。"""
    try:
        names = [e.rstrip("/") for e in json.loads(agents_listing)["entries"]
                 if e.endswith("/") and not e.startswith("_")]
    except Exception:   # 还没有 agents/ 这个目录，或文件服务暂时不在
        return []
    loaded = [(name, load(name)) for name in names]
    return [(name, found[0] if found else None) for name, found in loaded]


def roster() -> list[tuple[str, str | None]]:
    return describe_all(home_client.fetch("list", "agents"))
