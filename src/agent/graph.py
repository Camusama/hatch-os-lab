"""阶段一的演示图：规则路由 + 安全盒工具。

- 含“订单 / order”的消息 -> 走 check_order 工具：工具不碰凭证，
  调 hatch-os-lab 的 loginagent 完成登录填充，只拿回 filled 与打码账号。
- 其他消息 -> 原样回一句演示回复（未接真模型，阶段二再换）。

凭证路径（与 docs/ARCHITECTURE.md 第三节一致）：
  本图 -> loginagent /fill -> authd request-use + redeem -> 明文只进模拟页面
本进程的日志、状态、回复里永远不出现密码明文。
"""
import json
import os
import urllib.request

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph

LOGINAGENT_URL = os.environ.get("LOGINAGENT_URL", "http://localhost:18082")
VAULT_ENTRY_ID = os.environ.get("VAULT_ENTRY_ID", "")
VAULT_ORIGIN = os.environ.get("VAULT_ORIGIN", "https://www.bestbuy.com")


def check_order() -> str:
    """演示工具：查订单前先经安全盒登录。返回的只有填充结果与打码账号。"""
    if not VAULT_ENTRY_ID:
        return "演示条目未配置（缺 VAULT_ENTRY_ID），先用 vault_admin.py 建一条。"
    req = urllib.request.Request(
        LOGINAGENT_URL + "/fill",
        data=json.dumps({"entry_id": VAULT_ENTRY_ID, "origin": VAULT_ORIGIN}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
    except Exception as exc:  # 登录代理不可达时如实报错，不编造结果
        return f"安全盒登录代理调不通：{exc}"
    if result.get("filled"):
        return (
            f"已通过安全盒完成 {result['site']} 的登录填充"
            f"（账号 {result['username_hint']}），凭证全程没有经过我。"
            "演示环境没有真实订单数据，这一步验证的是登录链路本身。"
        )
    return f"安全盒填充未成功：{result}"


def respond(state: MessagesState):
    text = state["messages"][-1].content
    if isinstance(text, list):  # 多模态内容块时取文本拼接
        text = " ".join(str(part.get("text", "")) for part in text if isinstance(part, dict))
    if "订单" in text or "order" in text.lower():
        reply = check_order()
    else:
        reply = f"收到：{text}（演示模式，未接真模型；消息里带“订单”二字可触发安全盒演示工具）"
    return {"messages": [AIMessage(content=reply)]}


graph = (
    StateGraph(MessagesState)
    .add_node("respond", respond)
    .add_edge(START, "respond")
    .add_edge("respond", END)
    .compile()
)
