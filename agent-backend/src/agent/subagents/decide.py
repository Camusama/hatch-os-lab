"""Decision model（agent-layer 03）：快而便宜的小模型，只做决定不干活。

用途：派子对话时没点名，由它在名册里选一个 custom agent（见 spawning.py）。按供应商链依次尝试，每家 4 秒；第一家给出
候选集内的 choice 即采纳，全挂/全非法一律回落（fails open），
决定层是优化不是单点。每次决定记一行 decide_log（PG）。

供应商链：
- env DECIDE_PROVIDERS：JSON 数组 [{base_url, api_key, model}, ...]，
  顺序即优先级；base_url / api_key 省略时用 LLM_BASE_URL / LLM_API_KEY。
- 未配置：探活 LLM_BASE_URL 的 /models，从真实存在的模型里挑两个
  不同家族的便宜文本模型组链（DECIDE_MODEL 存在时排第一）。
"""
import json
import logging
import os
import time
import urllib.request

from agent.common import db

_log = logging.getLogger(__name__)
MODEL = os.environ.get("DECIDE_MODEL", "claude/claude-haiku-5-5")
PROVIDER_TIMEOUT = 4
CHAIN_TTL = 600  # 默认链的缓存秒数；探活失败不缓存

_chain_cache = (0.0, None)


def _gateway():
    return (os.environ.get("LLM_BASE_URL", "http://127.0.0.1:3425/v1"),
            os.environ.get("LLM_API_KEY", ""))


def _http_json(url, key, body=None):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=PROVIDER_TIMEOUT) as r:
        return json.loads(r.read())


def _family(model_id):
    """claude/claude-haiku-5-5 → claude；auto/gemini-helium → gemini。"""
    return model_id.rsplit("/", 1)[-1].split("-", 1)[0]


def _pick_models(models):
    """从 /models 的真实清单里挑至多两个不同家族的便宜文本模型。"""
    ids = {m["id"] for m in models}
    priced = []
    for i, m in enumerate(models):
        price = (m.get("pricing") or {}).get("completion")
        outputs = (m.get("modalities") or {}).get("output") or ["text"]
        if price is None or outputs != ["text"]:
            continue  # 没标价的、出图的不参与
        # 同价时优先网关的 auto/ 路由组，其次按清单顺序
        priced.append((float(price), not m["id"].startswith("auto/"), i, m["id"]))
    ranked = [p[-1] for p in sorted(priced)]
    picked = [MODEL] if MODEL in ids else ranked[:1]
    picked += [m for m in ranked
               if picked and _family(m) != _family(picked[0])][:1]
    return picked


def _default_chain():
    global _chain_cache
    ts, chain = _chain_cache
    if chain and time.time() - ts < CHAIN_TTL:
        return chain
    base, key = _gateway()
    try:
        picked = _pick_models(_http_json(base + "/models", key)["data"])
    except Exception as exc:
        _log.warning("决策模型清单没拉到：%s", exc)
        picked = []
    if not picked:  # 探活失败：仍试一次原来的单端点
        return [{"base_url": base, "api_key": key, "model": MODEL}]
    chain = [{"base_url": base, "api_key": key, "model": m} for m in picked]
    _chain_cache = (time.time(), chain)
    return chain


def _providers():
    raw = os.environ.get("DECIDE_PROVIDERS", "").strip()
    if raw:
        try:
            base, key = _gateway()
            chain = [{"base_url": p.get("base_url") or base,
                      "api_key": p.get("api_key", key),
                      "model": p["model"]} for p in json.loads(raw)]
            if chain:
                return chain
        except Exception as e:
            _log.warning("DECIDE_PROVIDERS 无法解析（%s），改用默认链", type(e).__name__)
    return _default_chain()


def _ask(provider, prompt, options):
    """问一家；拿不到候选集内的 choice 就抛异常。"""
    d = _http_json(provider["base_url"].rstrip("/") + "/chat/completions",
                   provider["api_key"],
                   {"model": provider["model"],
                    "messages": [{"role": "user", "content": prompt}],
                    # 会思考的模型把思考也算进额度，200 会把 JSON 截断
                    "max_tokens": 1000})
    text = d["choices"][0]["message"]["content"] or ""
    if "{" not in text or "}" not in text:
        raise ValueError("回答里没有 JSON")
    parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if parsed.get("choice") not in options:
        raise ValueError(f"choice 不在候选集内：{str(parsed.get('choice'))[:60]}")
    return {"choice": parsed["choice"], "reason": parsed.get("reason", "")}


def decide(scene, options, context, fallback=None):
    """从 options 里选一个，返回 {"choice", "reason", "provider", "model"}。

    provider 是链里的序号（0 起）；回落时 provider/model 为 None。
    有供应商失败时附 "errors"，说明前面几家为什么没被采纳。"""
    prompt = (
        f"你是一个快速决策器。场景：{scene}\n"
        f"候选（只能从中选一个，原样返回）：{options}\n"
        f"上下文：{context}\n"
        '只输出 JSON：{"choice": "<候选之一>", "reason": "<一句话>"}'
    )
    t0 = time.time()
    result, errors, last_model = None, [], None
    for i, p in enumerate(_providers()):
        last_model = p["model"]
        try:
            result = {**_ask(p, prompt, options),
                      "provider": i, "model": p["model"]}
            break
        except Exception as e:
            errors.append({"provider": i, "model": p["model"],
                           "error": str(e)[:200]})
    if result is None:
        result = {"choice": fallback,
                  "reason": "decide 回落：" + "；".join(
                      f"[{x['provider']}] {x['error']}" for x in errors),
                  "provider": None, "model": None}
    if errors:
        result["errors"] = errors
    _log_decision(scene, last_model, int((time.time() - t0) * 1000), result)
    return result


def _log_decision(scene, model, ms, result) -> None:
    try:
        with db.connect() as c:
            c.execute("insert into decide_log (scene, model, ms, result) "
                      "values (%s, %s, %s, %s)",
                      (scene, model, ms, json.dumps(result, ensure_ascii=False)))
    except Exception as exc:
        _log.warning("这次决定没记进 decide_log：%s", exc)
