"""把一份 Markdown 切成带行号的小段，和取关键词。都是纯函数。"""
import re

TARGET, MAX = 12, 600   # 攒够这么多字，遇到空行或下一条就断开：一件事一段，找得准；最长多少字
_WORD = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")


def split(text):
    """→ [(起始行, 结束行, 文字)]，行号从 1 起。标题总是开新的一段。"""
    out, held, first = [], [], 1

    def close(last):
        body = "\n".join(held).strip()
        if body:
            out.append((first, last, body[:MAX * 2]))

    for number, line in enumerate(text.splitlines(), 1):
        size = sum(map(len, held))
        heading = line.startswith("#") and any(h.strip() and not h.startswith("#") for h in held)
        if held and (heading or size + len(line) > MAX or (size > TARGET and (not line.strip() or line.startswith(("- ", "* "))))):
            close(number - 1)
            held = []
        if not held:
            first = number
            if not line.strip():
                continue
        held.append(line)
    close(len(text.splitlines()))
    return out


def tokens(text):
    """英文按词；中文没有空格，按相邻两个字。"""
    found = set()
    for run in _WORD.findall(text.lower()):
        if run[0] < "\u3400" or len(run) == 1:
            found.add(run)
        else:
            found |= {run[i:i + 2] for i in range(len(run) - 1)}
    return found
