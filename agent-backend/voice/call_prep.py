"""一次外呼的准备（对方号码、目标、背景简报）：callserver 拨号前写，bot 接通后读。"""
import json
import time
from pathlib import Path

CALL_FILE = Path(__file__).resolve().parent / "state" / "latest-call.json"
VALID_S = 600   # 准备好之后这么久还没接通，就不再算这次通话的


def save(number: str, goal: str, brief: str) -> None:
    CALL_FILE.parent.mkdir(exist_ok=True)
    CALL_FILE.write_text(
        json.dumps(
            {"number": number, "goal": goal, "brief": brief, "ts": time.time()},
            ensure_ascii=False,
        )
    )


def latest() -> dict:
    """最近一次准备，不管过没过期；没有或读不出来返回空字典。"""
    try:
        return json.loads(CALL_FILE.read_text())
    except Exception:
        return {}


def current() -> tuple[str, str]:
    """这次通话的 (目标, 背景)；没有准备过或已过期就是两个空串。"""
    call = latest()
    if time.time() - call.get("ts", 0) >= VALID_S:
        return "", ""
    return call.get("goal", ""), call.get("brief", "")
