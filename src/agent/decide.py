"""Decision model（agent-layer 03）：快而便宜的小模型，只做决定不干活。

用途：spawn 时选哪个 custom agent、子对话回报要不要唤醒主对话、
routines 材料的取舍。失败/超时一律回落（fails open），决定层
是优化不是单点。每次决定记一行 decide_log（PG）。
"""
import json
import os
import time
import urllib.request

MODEL = os.environ.get("DECIDE_MODEL", "claude/claude-haiku-5-5")


def _pg():
    import psycopg
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10)


def decide(scene, options, context, fallback=None):
    """从 options 里选一个，返回 {"choice": ..., "reason": ...}。"""
    base = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:3425/v1")
    key = os.environ.get("LLM_API_KEY", "")
    prompt = (
        f"你是一个快速决策器。场景：{scene}\n"
        f"候选（只能从中选一个，原样返回）：{options}\n"
        f"上下文：{context}\n"
        '只输出 JSON：{"choice": "<候选之一>", "reason": "<一句话>"}'
    )
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 200,
    }).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read())
        text = d["choices"][0]["message"]["content"]
        parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
        choice = parsed.get("choice")
        if choice not in options:
            choice = fallback
        result = {"choice": choice, "reason": parsed.get("reason", "")}
    except Exception as e:
        result = {"choice": fallback, "reason": f"decide 回落：{e}"}
    ms = int((time.time() - t0) * 1000)
    try:
        with _pg() as c:
            c.execute("insert into decide_log (scene, model, ms, result) "
                      "values (%s, %s, %s, %s)",
                      (scene, MODEL, ms, json.dumps(result, ensure_ascii=False)))
    except Exception:
        pass
    return result
