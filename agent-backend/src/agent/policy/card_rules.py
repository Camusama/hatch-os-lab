"""审批卡的规矩（无 I/O）：动作在哪一端跑、能批到什么范围、点下去的这个批准收不收。"""
import datetime as dt
import re

from agent.policy import approval

SCOPES = {"once": "只这一次", "thread": "本对话内", "always": "以后都允许"}
_ENV = re.compile(r"\[env=([^\]\s]+)(?: timeout=(\d+))?\]")
_ON_VM = re.compile(r"(?:fork_sandbox|drop_fork|sandbox) ")   # 复制电脑、沙箱的存档：内容里没有 env，但动的就是沙箱


def place_of(content: str) -> str | None:
    """这个动作在哪一端跑：sandbox / host / cloud / microvm；和在哪跑无关的（写你的文件、对外发消息）是 None。"""
    env = _ENV.match(content)
    if env:
        return env[1] if env[1] in ("host", "cloud", "microvm") else "sandbox"
    return "sandbox" if _ON_VM.match(content) else None


def timeout_of(content: str) -> int | None:
    """命令最多跑几秒；不是跑命令的是 None。"""
    env = _ENV.match(content)
    if not env or _ON_VM.match(content[env.end():].lstrip()):   # 云端的复制与恢复也写了 env，但不是跑命令
        return None
    return int(env[2] or approval.COMMAND_DEFAULT_S)


def scopes_for(place: str | None) -> tuple[str, ...]:
    """直接在主人电脑上跑的，不给「以后都允许」。"""
    return ("once", "thread") if place == "host" else tuple(SCOPES)


def when(stamp: str) -> dt.datetime:
    return dt.datetime.fromisoformat(stamp)


def chosen_scope(answer) -> str | None:
    """这个答复批的范围，没写就是只这一次；不是批准的没有范围。"""
    if not isinstance(answer, dict) or answer.get("decision") != "approve":
        return None
    return str(answer.get("scope") or "once")


def refusal(card, answer, now: dt.datetime | None = None) -> tuple[str, str] | None:
    """纯函数：对着这张卡，这个批准收不收，不收给出 (代码, 给人看的话)。拒绝随时都收：不会执行任何东西。
    没有这几个字段的是改版前弹出来的旧卡，照收，但只当作一次。"""
    scope = chosen_scope(answer)
    if scope is None or not isinstance(card, dict) or card.get("type") != "approval_request":
        return None
    if card.get("expires_at") and when(card["expires_at"]) <= (now or dt.datetime.now(dt.timezone.utc)):
        return "card_expired", "这张卡已经过期，这次没有执行。可以点「拒绝」关掉它，需要的话让助手重新来一次"
    if scope not in [o["scope"] for o in card.get("options") or [{"scope": "once"}]]:
        return "scope_not_offered", "这张卡不能这样批，这次没有执行"
    return None
