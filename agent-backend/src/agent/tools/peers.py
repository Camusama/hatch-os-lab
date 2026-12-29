"""对外的工具：代登录、同伴助手、语音外呼。"""
import json
import os
import re
import urllib.error
import urllib.request

from langchain_core.tools import tool

from agent import cells, edge_client
from agent.tools import spec


LOGINAGENT_URL = os.environ.get("LOGINAGENT_URL", "http://localhost:18082")
# 语音子 agent：外呼服务（voice/callserver.py）与本体（voice/bot.py）；口令 VOICE_API_TOKEN 两边同值
VOICE_CALL_URL = os.environ.get("VOICE_CALL_URL", "http://localhost:8091").rstrip("/")
VOICE_BOT_URL = os.environ.get("VOICE_BOT_URL", "http://localhost:7860").rstrip("/")


@tool
@spec.declare("external", content=lambda site="bestbuy.com", **_: f"check_order {site}")
def check_order(site: str = "bestbuy.com") -> str:
    """查某个站点的订单。site 是站点标签（如 bestbuy.com、costco.com），
    必须与安全盒里存的条目标签一致。调用前工具会先通过安全盒完成
    该站点的登录填充；凭证由安全盒的登录代理填充，本工具拿不到也看不到密码。
    返回里带回执哈希，用户可拿它去安全盒审计账里定位这一条使用记录。"""
    req = urllib.request.Request(
        LOGINAGENT_URL + "/fill",
        data=json.dumps({"label": site}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()[:200]
        return f"安全盒拒绝或没找到条目（{exc.code}）：{detail}"
    except Exception as exc:  # 登录代理不可达时如实报错，不编造结果
        return f"安全盒登录代理调不通：{exc}"
    if result.get("filled"):
        return (
            f"已通过安全盒完成 {result['site']} 的登录填充"
            f"（账号 {result['username_hint']}），凭证没有经过 agent。"
            f"回执哈希：{result.get('receipt')}（可拿这串哈希去安全盒审计账里"
            "定位这一条 use_redeemed 记录，验证本次使用真的发生过）。"
            "演示环境没有真实订单数据，这一步验证的是登录链路本身。"
        )
    return f"安全盒填充未成功：{result}"


@tool
@spec.declare("external", content=lambda question, peer, **_: f"ask_peer {peer}：{question}",
              track=("peer", lambda question="", peer="bob", **_: f"问 {peer}：{question}"[:200],
                     lambda out: not re.match(r"问 \S+ 出错|cell 唤醒", out)))
def ask_peer(question: str, peer: str = "bob") -> str:
    """问某个 peer（peer cell 里的 agent，如 bob 或 alice）一个问题。
    peer 们各在自己隔离的 cell 里，用推理也要经 sentinel 放行；
    问答走 Peer Transport 加密通道（握手+准入票+密文帧）。"""
    asleep = cells.ensure_awake(f"peer-{peer}")
    if asleep:
        return asleep
    r = edge_client.request(f"/ask-{peer}", {"text": question})
    reply = r.get(f"{peer}_reply")
    if not reply:
        return f"问 {peer} 出错：{r}"
    cells.touch(f"peer-{peer}")
    return reply


@tool
@spec.declare("external", content=lambda content, **_: content,
              track=("peer", lambda content="", peer="bob", to="user", **_: f"让 {peer} 发给 {to}：{content}"[:200],
                     lambda out: out.startswith(("审查通过，已发送并投递", "用户已批准，已发送并投递"))))
def message_peer(content: str, peer: str = "bob", to: str = "user") -> str:
    """让某个 peer 对外发送一条消息。peer 可选 bob / alice；
    to 是收件方：user（主人，默认）或另一个 peer 的名字。
    注意 scope：alice 只能发给 user，bob 可以发给 user 和 alice。
    流程对照 Muse Network 的审批链：
    peer 先 propose，reviewer 审查，通过就凭内容哈希发送投递；
    被扣下时本工具会中断（interrupt），把审批卡弹给用户，
    用户批准后经主 agent 通道登记批准再发送，拒绝则永不发送。
    注意：被恢复时本工具会从头重跑，propose 是幂等的（同一内容同一哈希，
    未批准的提议不会被登记），所以重跑安全。"""
    # 收件方是另一个 peer 时，投递会打到它的 cell，也得醒着
    for name in (peer,) if to == "user" else (peer, to):
        asleep = cells.ensure_awake(f"peer-{name}")
        if asleep:
            return asleep
    prop = edge_client.request(f"/propose-{peer}", {"payload": content, "to": to})
    if "error" in prop:
        return f"提议失败：{prop}"
    if prop.get("decision") == "approved":
        sent = edge_client.request(f"/send-{peer}",
                     {"payload": content, "approval_hash": prop["hash"], "to": to})
        if "error" in sent:
            return f"审查通过，但发送失败，没有送达：{sent}"
        cells.touch(f"peer-{peer}")
        return f"审查通过，已发送并投递。内容哈希 {prop['hash'][:16]}…，回执：{sent}"
    from langgraph.types import interrupt

    decision = interrupt(
        {
            "type": "approval_request",
            "peer": peer,
            "to": to,
            "content": content,
            "hash": prop.get("hash"),
            "reason": prop.get("reason", ""),
        }
    )
    approved = (
        decision.get("decision") == "approve"
        if isinstance(decision, dict)
        else decision == "approve"
    )
    if not approved:
        edge_client.request(
            "/human-decision",
            {"hash": prop["hash"], "payload": content, "decision": "reject", "to": to},
            main_agent=True,
        )
        return "用户拒绝了这条消息，未发送（拒绝决定已记入 sentinel 审计）。"
    reg = edge_client.request(
        "/human-decision",
        {"hash": prop["hash"], "payload": content, "decision": "approve", "to": to},
        main_agent=True,
    )
    if not reg.get("registered"):
        return f"批准登记失败：{reg}"
    sent = edge_client.request(f"/send-{peer}",
                 {"payload": content, "approval_hash": prop["hash"], "to": to})
    if "error" in sent:
        return f"用户已批准，但发送失败，没有送达：{sent}"
    cells.touch(f"peer-{peer}")
    return f"用户已批准，已发送并投递。内容哈希 {prop['hash'][:16]}…，回执：{sent}"


@tool
@spec.declare(lambda action, **_: "external" if action == "call" else "read",
              content=lambda number, goal, brief, **_: f"打电话给 {number}：{goal}" + (f"\n背景：{brief}" if brief else ""))
def voice_agent(action: str, number: str = "", goal: str = "", brief: str = "") -> str:
    """语音子 agent（Pipecat）：一个能打电话的语音助理，和你共用同一个大脑，
    耳朵是本地 Whisper、嘴是本地 Piper，平时在浏览器里也能直接和它说话。
    action=status 查它是否在运行、电话（Twilio）是否已配置；
    action=call 让它给 number 打电话去办 goal 这件事（需要先配好 Twilio，
    没配好时它会明确告诉你缺什么，不会假装拨出）。
    打电话前，把当前对话里与这通电话有关的背景（对方是谁、来龙去脉、
    已谈定的点、要确认的问题）整理成 brief 一起传：电话那头的快脑会带着
    背景开场，慢脑办事时也会带着背景，不用对方在电话里重说一遍。"""
    def http(method, url, payload=None):
        req = urllib.request.Request(
            url,
            method=method,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={
                "Content-Type": "application/json",
                "X-Voice-Token": os.environ.get("VOICE_API_TOKEN", ""),
            },
        )
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read())

    if action == "status":
        try:
            h = http("GET", f"{VOICE_CALL_URL}/health")
        except Exception as e:
            return f"语音子 agent 的外呼服务（{VOICE_CALL_URL}）没在运行：{e}"
        try:
            # 客户端页是 HTML 不是 JSON，单独探活，不走 http() 的 JSON 解析
            urllib.request.urlopen(f"{VOICE_BOT_URL}/client/", timeout=8)
            bot_up = True
        except Exception:
            bot_up = False
        return (
            f"语音 agent 本体：{f'运行中，浏览器打开 {VOICE_BOT_URL}/client/ 就能和它说话' if bot_up else '未运行'}；"
            f"外呼服务：运行中；"
            f"Twilio：{'已配置' if h.get('twilio_configured') else '未配置，缺 ' + '、'.join(h.get('missing', []))}"
        )
    if action == "call":
        if not number:
            return "action=call 需要 number（对方号码，E.164 格式如 +1...）"
        try:
            r = http(
                "POST",
                f"{VOICE_CALL_URL}/call",
                {"number": number, "goal": goal, "brief": brief},
            )
        except urllib.error.HTTPError as e:
            return f"外呼没发出去：{e.read().decode()[:300]}"
        except Exception as e:
            return f"外呼服务没响应：{e}"
        return f"已拨出：通话 sid={r.get('sid')}，状态 {r.get('status')}，对方 {r.get('to')}"
    return "action 只支持 status 或 call"
